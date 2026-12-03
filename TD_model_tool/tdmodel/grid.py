"""138 kV island network built from the substation, corridor and source tables, and the hourly AC power flow."""
import time, warnings
import numpy as np, pandas as pd, pandapower as pp
from pandapower.control import DiscreteTapControl

warnings.filterwarnings('ignore')
MI = 1.609344
# 795 kcmil 26/7 ACSR "Drake" on 138 kV structures
DRAKE = dict(r_ohm_per_km=0.138 / MI, x_ohm_per_km=0.76 / MI,
             c_nf_per_km=5.6e-6 / MI / (2 * np.pi * 60) * 1e9, max_i_ka=0.910)
LOAD_PF = 0.97
Q_RATIO = {'solar': 0.33, 'wind': 0.33, 'hydro': 0.6, 'storage': 0.7, 'dispatchable': 0.6, 'demand_response': 0.0}


def _trafo(net, hv, lv, mva, name, vk=10.0, vkr=0.3):
    return pp.create_transformer_from_parameters(
        net, hv_bus=hv, lv_bus=lv, sn_mva=mva, vn_hv_kv=net.bus.vn_kv.at[hv], vn_lv_kv=net.bus.vn_kv.at[lv],
        vk_percent=vk, vkr_percent=vkr, pfe_kw=mva * 1.0, i0_percent=0.05, name=name)


def build(inp):
    subs, cor, src = inp['subs'], inp['cor'], inp['src']
    net = pp.create_empty_network(name='Islanded 138 kV system', f_hz=60.0)
    b138, b12 = {}, {}
    for _, s in subs.iterrows():
        b138[s['name']] = pp.create_bus(net, vn_kv=138.0, name=f"{s['name']} 138 kV")
    for _, c in cor.iterrows():
        for k in range(int(c.circuits)):
            pp.create_line_from_parameters(net, b138[c['from']], b138[c['to']], length_km=float(c.miles) * MI,
                                           name=f"{c['from']}-{c['to']} #{k + 1}", **DRAKE)
    for _, s in subs.iterrows():   # shunt reactors (absorb line charging at light load)
        if s.reactor_mvar > 0:
            pp.create_shunt(net, b138[s['name']], q_mvar=float(s.reactor_mvar), name=f"{s['name']} reactor")
    lcs = subs[subs.kind.str.lower() == 'load_center']
    for _, s in lcs.iterrows():
        n = s['name']
        b12[n] = pp.create_bus(net, vn_kv=12.47, name=f'{n} 12 kV')
        for k in range(int(s.banks)):
            ti = _trafo(net, b138[n], b12[n], float(s.bank_mva), f'{n} 138/12 kV bank {k + 1}', vk=10.0, vkr=0.5)
            net.trafo.loc[ti, ['tap_side', 'tap_neutral', 'tap_min', 'tap_max', 'tap_step_percent', 'tap_pos',
                               'tap_changer_type']] = ['hv', 0, -16, 16, 0.625, 0, 'Ratio']
            DiscreteTapControl(net, element_index=ti, vm_lower_pu=1.01, vm_upper_pu=1.03, side='lv')
        pp.create_load(net, b12[n], p_mw=0.0, q_mvar=0.0, name=f'{n} load')
    # grid-forming reference: the largest transmission storage at a load center, else the largest storage
    st = src[(src.kind == 'storage') & (src.connection != 'behind_meter')]
    st_lc = st[st.bus_sub.isin(lcs.name)]
    gf = st[st.grid_forming.astype(str).str.strip().str.lower().isin(['yes', 'y', 'true', '1'])]
    if len(gf):
        slack_src = gf.sort_values('mw', ascending=False)['name'].iloc[0]
    elif len(st):
        slack_src = (st_lc if len(st_lc) else st).sort_values('mw', ascending=False)['name'].iloc[0]
    else:
        slack_src = None
    inp['slack_source'] = slack_src
    gen_map, sgen_map = {}, {}
    for _, r in src.iterrows():
        if r.connection == 'behind_meter' or r.kind in ('load',):
            continue
        if r.connection == 'distribution':      # 12 kV-connected: injection at the load center's 12 kV bus
            bus12 = b12.get(r.bus_sub) or list(b12.values())[0]
            sgen_map[r['name']] = pp.create_sgen(net, bus12, p_mw=0.0, name=r['name'])
            continue
        lv = pp.create_bus(net, vn_kv=34.5, name=f"{r['name']} 34.5 kV")
        q = Q_RATIO.get(r.kind, 0.33) * r.mw
        # step-up transformer sized for full output at full reactive capability, plus 5 %
        _trafo(net, b138[r.bus_sub], lv, max(5.0, round(1.05 * np.hypot(r.mw, q), 1)), f"GSU {r['name']}")
        vset = 1.02 if r.bus_sub in b12 else 1.01
        if r['name'] == slack_src:
            pp.create_ext_grid(net, lv, vm_pu=1.02, name=f"{r['name']} (grid-forming reference)")
        else:
            gen_map[r['name']] = pp.create_gen(net, lv, p_mw=0.0, vm_pu=vset, min_q_mvar=-q, max_q_mvar=q,
                                               name=r['name'], controllable=False)
    if slack_src is None:   # no storage at all: put a reference at the biggest load center and flag it
        big = lcs.sort_values('load_share', ascending=False)['name'].iloc[0]
        pp.create_ext_grid(net, b138[big], vm_pu=1.02, name='REFERENCE (no grid-forming storage submitted)')
        inp['warnings'].append('No storage submitted: an ideal reference source was placed at '
                               f'{big}. An islanded grid needs grid-forming storage.')
    inp['net_maps'] = dict(gen=gen_map, sgen=sgen_map, b138=b138, b12=b12)
    return net


def _schedule(inp):
    """Arrays of MW per step for every network element."""
    src, X, served = inp['src'], inp['X'], inp['served']
    subs = inp['subs']
    lcs = subs[subs.kind.str.lower() == 'load_center']
    btm = [n for n, c, k in zip(src.name, src.connection, src.kind) if c == 'behind_meter' and k != 'load']
    btm_total = X[btm].sum(axis=1) if btm else 0.0
    # served load already nets out shed load; behind-the-meter output reduces what the substation serves
    loads = {s['name']: (served * s.load_share - btm_total * s.load_share) for _, s in lcs.iterrows()}
    return loads


def run_timeseries(net, inp, log=print, every=1):
    maps = inp['net_maps']
    X = inp['X']
    loads = _schedule(inp)
    src = inp['src'].set_index('name')
    gen_names = list(maps['gen'])
    gidx = np.array([maps['gen'][n] for n in gen_names], dtype=int)
    gkind = np.array([src.at[n, 'kind'] for n in gen_names])
    sg_names = list(maps['sgen'])
    sidx = np.array([maps['sgen'][n] for n in sg_names], dtype=int)
    lidx = {n: net.load.index[net.load.name == f'{n} load'][0] for n in loads}
    tanphi = np.tan(np.arccos(LOAD_PF))
    Gp = X[gen_names].values if gen_names else np.zeros((len(X), 0))
    Sp = X[sg_names].values if sg_names else np.zeros((len(X), 0))
    L = {n: v.values for n, v in loads.items()}
    lines, trafos, buses = list(net.line.name), list(net.trafo.name), list(net.bus.name)
    steps = np.arange(0, len(X), every)
    rec = dict(ok=np.zeros(len(steps), bool), loss_line=np.full(len(steps), np.nan),
               loss_trafo=np.full(len(steps), np.nan), slack_p=np.full(len(steps), np.nan),
               L=np.full((len(steps), len(lines)), np.nan), P=np.full((len(steps), len(lines)), np.nan),
               T=np.full((len(steps), len(trafos)), np.nan), V=np.full((len(steps), len(buses)), np.nan))
    always_on = np.isin(gkind, ['storage', 'hydro'])
    t0 = time.time()
    for k, t in enumerate(steps):
        if len(gidx):
            p = Gp[t]
            net.gen.loc[gidx, 'p_mw'] = p
            net.gen.loc[gidx, 'in_service'] = always_on | (np.abs(p) > 0.05)
        if len(sidx):
            net.sgen.loc[sidx, 'p_mw'] = Sp[t]
        for n, i in lidx.items():
            net.load.at[i, 'p_mw'] = L[n][t]
            net.load.at[i, 'q_mvar'] = max(L[n][t], 0.0) * tanphi
        try:
            pp.runpp(net, enforce_q_lims=True, numba=True, run_control=True, max_iteration=30)
            rec['ok'][k] = True
        except Exception:
            continue
        rec['loss_line'][k] = net.res_line.pl_mw.sum()
        rec['loss_trafo'][k] = net.res_trafo.pl_mw.sum()
        rec['slack_p'][k] = net.res_ext_grid.p_mw.sum()
        rec['L'][k] = net.res_line.loading_percent.values
        rec['P'][k] = net.res_line.p_from_mw.values
        rec['T'][k] = net.res_trafo.loading_percent.values
        rec['V'][k] = net.res_bus.vm_pu.values
        if k % 1000 == 0:
            log(f'    {k:,}/{len(steps):,} steps  {time.time() - t0:.0f} s')
    idx = X.index[steps]
    R = pd.DataFrame({'converged': rec['ok'], 'loss_line_mw': rec['loss_line'], 'loss_trafo_mw': rec['loss_trafo'],
                      'slack_p_mw': rec['slack_p']}, index=idx)
    R = pd.concat([R, pd.DataFrame(rec['L'], index=idx, columns=[f'L|{n}' for n in lines]),
                   pd.DataFrame(rec['P'], index=idx, columns=[f'P|{n}' for n in lines]),
                   pd.DataFrame(rec['T'], index=idx, columns=[f'T|{n}' for n in trafos]),
                   pd.DataFrame(rec['V'], index=idx, columns=[f'V|{n}' for n in buses])], axis=1)
    log(f'    done: {rec["ok"].sum():,} of {len(steps):,} steps converged in {time.time() - t0:.0f} s')
    return R


def set_step(net, inp, t):
    """Set the network to step t (used by the contingency screen)."""
    maps, X = inp['net_maps'], inp['X']
    src = inp['src'].set_index('name')
    loads = _schedule(inp)
    for n, i in maps['gen'].items():
        p = float(X[n].iloc[t])
        net.gen.at[i, 'p_mw'] = p
        net.gen.at[i, 'in_service'] = src.at[n, 'kind'] in ('storage', 'hydro') or abs(p) > 0.05
    for n, i in maps['sgen'].items():
        net.sgen.at[i, 'p_mw'] = float(X[n].iloc[t])
    for n, v in loads.items():
        i = net.load.index[net.load.name == f'{n} load'][0]
        p = float(v.iloc[t])
        net.load.at[i, 'p_mw'] = p
        net.load.at[i, 'q_mvar'] = max(p, 0.0) * np.tan(np.arccos(LOAD_PF))
