"""Outage checks.
P1 (NERC TPL-001): lose one circuit or one 138/12 kV bank; AC power flow re-solved in stress hours.
P7: lose both circuits of a corridor (common structure, e.g. wildfire shutoff); capacity check in every hour.
"""
import numpy as np, pandas as pd, pandapower as pp
import pandapower.topology as top
import networkx as nx
from .grid import set_step

V_MIN, V_MAX = 0.90, 1.10        # post-contingency voltage limits (CAISO planning standards)


def stress_hours(inp, R, n_each=25):
    X = inp['X']
    pos = {t: k for k, t in enumerate(X.index)}
    sel = set()
    corridors = sorted({c.rsplit(' #', 1)[0] for c in R.columns if c.startswith('P|')})
    for c in corridors:
        f = R[[k for k in R.columns if k.startswith(f'P|{c} #')]].sum(axis=1).abs()
        sel |= set(f.nlargest(n_each).index)
    sel |= set(inp['served'].loc[R.index].nlargest(n_each).index)
    st = [n for n, k, cn in zip(inp['src'].name, inp['src'].kind, inp['src'].connection)
          if k == 'storage' and cn != 'behind_meter']
    if st:
        sel |= set(X.loc[R.index, st].sum(axis=1).nsmallest(n_each).index)
    return sorted(pos[t] for t in sel)


def p1(net, inp, R, log=print):
    hours = stress_hours(inp, R)
    cont = [('line', i, n) for i, n in net.line.name.items()]
    for n in inp['net_maps']['b12']:
        ti = net.trafo.index[net.trafo.name == f'{n} 138/12 kV bank 1']
        if len(ti) and (net.trafo.name.str.startswith(f'{n} 138/12')).sum() > 1:
            cont.append(('trafo', ti[0], f'{n} 138/12 kV bank 1'))
    banks = net.trafo.name.str.contains('138/12')
    rows = []
    log(f'    {len(hours)} stress hours x {len(cont)} outages')
    for t in hours:
        set_step(net, inp, t)
        for kind, idx, name in cont:
            tab = net.line if kind == 'line' else net.trafo
            tab.at[idx, 'in_service'] = False
            rec = dict(time=inp['X'].index[t], outage=name)
            try:
                pp.runpp(net, enforce_q_lims=True, numba=True, run_control=True, max_iteration=30)
                ll = net.res_line.loading_percent.where(net.line.in_service)
                bl = net.res_trafo.loading_percent.where(banks & net.trafo.in_service)
                v = net.res_bus.vm_pu
                rec.update(converged=True, max_line_pct=ll.max(), worst_line=net.line.name[ll.idxmax()],
                           max_bank_pct=bl.max() if bl.notna().any() else np.nan,
                           v_min=v.min(), v_max=v.max())
            except Exception:
                rec.update(converged=False)
            tab.at[idx, 'in_service'] = True
            rows.append(rec)
    df = pd.DataFrame(rows)
    df['pass'] = df.converged & (df.max_line_pct <= 100) & (df.max_bank_pct.fillna(0) <= 100) & \
        (df.v_min >= V_MIN) & (df.v_max <= V_MAX)
    summ = df.groupby('outage').agg(hours_tested=('pass', 'size'), hours_failed=('pass', lambda s: int((~s).sum())),
                                    max_line_pct=('max_line_pct', 'max'), max_bank_pct=('max_bank_pct', 'max'),
                                    v_min=('v_min', 'min'), v_max=('v_max', 'max')).reset_index()
    summ['result'] = np.where(summ.hours_failed == 0, 'PASS', 'FAIL')
    return df, summ


def p7(net, inp):
    """Both circuits of each corridor out. Generation stranded behind the outage (or an island's surplus) must be
    covered by headroom on storage, dispatchable plants and demand response that stay connected to the reference."""
    src, X, subs = inp['src'], inp['X'], inp['subs']
    lcs = subs[subs.kind.str.lower() == 'load_center'].set_index('name')
    sub_of_bus = {b: s for s, b in inp['net_maps']['b138'].items()}
    slack_bus138 = None
    for _, r in src.iterrows():
        if r['name'] == inp.get('slack_source'):
            slack_bus138 = inp['net_maps']['b138'][r.bus_sub]
    if slack_bus138 is None:
        slack_bus138 = inp['net_maps']['b138'][lcs.load_share.idxmax()]
    corridors = sorted({n.rsplit(' #', 1)[0] for n in net.line.name})
    tx = src[src.connection != 'behind_meter']
    head_kinds = ('storage', 'dispatchable', 'hydro')
    btm = [n for n, c, k in zip(src.name, src.connection, src.kind) if c == 'behind_meter' and k != 'load']
    dr = [n for n, k in zip(src.name, src.kind) if k == 'demand_response']
    load_net = inp['served'] - (X[btm].sum(axis=1) if btm else 0.0)
    rows = []
    for c in corridors:
        out = net.line.index[net.line.name.str.startswith(c + ' #')]
        g = top.create_nxgraph(net, include_lines=net.line.index.difference(out), include_trafos=False)
        g138 = g.subgraph([b for b in g.nodes if b in sub_of_bus])
        comps = [set(sub_of_bus[b] for b in cc) for cc in nx.connected_components(g138)]
        main = next(cc for cc in comps if sub_of_bus[slack_bus138] in cc)
        lost = pd.Series(0.0, index=X.index)
        island_short = pd.Series(0.0, index=X.index)
        for cc in comps:
            if cc is main:
                continue
            members = tx[tx.bus_sub.isin(cc)]
            gen_in = X[members.name].sum(axis=1) if len(members) else 0.0
            share = lcs.load_share.reindex(list(cc)).fillna(0).sum()
            load_in = load_net * share
            if share == 0:
                lost += gen_in.clip(lower=0) if len(members) else 0.0
            else:
                hk = members[members.kind.isin(head_kinds)]
                head = sum((mw - X[n]) for n, mw in zip(hk.name, hk.mw)) if len(hk) else 0.0
                has_gf = members.kind.isin(['storage', 'dispatchable', 'hydro']).any()   # synchronous engines and hydro can form a grid too
                bal = gen_in - load_in
                lost += bal.clip(lower=0)                      # island surplus no longer reaches the main system
                island_short += (-bal - head).clip(lower=0) if has_gf else load_in.clip(lower=0)
        m = tx[tx.bus_sub.isin(main)]
        hk = m[m.kind.isin(head_kinds)]
        head = sum((mw - X[n]) for n, mw in zip(hk.name, hk.mw)) if len(hk) else 0.0
        if dr:
            head = head + sum(src.set_index('name').at[n, 'mw'] - X[n] for n in dr)
        # load cut off from the main system moves the main system toward surplus, not shortfall
        short = (lost - head).clip(lower=0) + island_short
        rows.append(dict(corridor=c, max_generation_cut_off_mw=float(lost.max()),
                         hours_short=int((short > 0.01).sum()), max_shortfall_mw=float(short.max()),
                         shortfall_mwh_if_out_all_year=float(short.sum()),
                         splits_load=any(lcs.load_share.reindex(list(cc)).fillna(0).sum() > 0
                                         for cc in comps if cc is not main),
                         result='PASS' if short.max() <= 0.01 else 'CHECK'))
    return pd.DataFrame(rows)
