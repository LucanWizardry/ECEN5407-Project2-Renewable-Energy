"""T&D model: one command from the group's input files to an Excel results workbook.

    python run_model.py            # full run (about 10 minutes for a year of hourly data)
    python run_model.py --quick    # every 4th hour, about 3 minutes, for checking inputs

Reads inputs/ (see README.md) and writes outputs/TD_results.xlsx, outputs/summary.txt and two figures.
"""
import argparse, os, sys, time, warnings
import numpy as np, pandas as pd

warnings.filterwarnings('ignore')
HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)
from tdmodel import inputs as I, grid as G, contingency as C, feeder as F, costs as K  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--inputs', default='inputs')
    ap.add_argument('--outputs', default='outputs')
    ap.add_argument('--quick', action='store_true', help='run every 4th hour (fast check)')
    ap.add_argument('--keep-step', action='store_true', help='run 5-minute data at 5 minutes instead of hourly')
    ap.add_argument('--skip-contingency', action='store_true')
    ap.add_argument('--skip-feeder', action='store_true')
    ap.add_argument('--greedy', action='store_true',
                    help='dispatch auto storage with a simple rule instead of a year-ahead schedule')
    ap.add_argument('--coverage', action='store_true',
                    help='only check that supply covers the load in every step (seconds, no power flow)')
    a = ap.parse_args()
    os.makedirs(a.outputs, exist_ok=True)
    T0 = time.time()
    log = lambda s: print(s, flush=True)

    log('1/6 Reading inputs')
    inp = I.load_inputs(a.inputs, keep_step=a.keep_step, log=log)
    inp['greedy'] = a.greedy
    inp = I.balance(inp)
    if inp.get('dispatch_method'):
        log(f"  auto sources dispatched by: {inp['dispatch_method']}")
    src, bal, h = inp['src'], inp['balance'], inp['step_h']
    hours_total = len(bal) * h
    yr = 8760 / hours_total                       # scale energies to one year if the data are not a full year
    for w in inp['warnings']:
        log(f'  ! {w}')

    if a.coverage:
        coverage_report(a.outputs, inp, yr)
        return
    log('2/6 Building the network')
    net = G.build(inp)
    log(f'  {len(inp["subs"])} substations, {len(net.line)} circuits, {len(src)} sources; '
        f'grid-forming reference: {inp["slack_source"]}')

    every = 4 if a.quick else 1
    log(f'3/6 Hourly AC power flow ({len(bal) // every:,} steps)')
    R = G.run_timeseries(net, inp, log=log, every=every)
    ok = R[R.converged]

    p1d = p1s = p7 = None
    if not a.skip_contingency:
        log('4/6 Outage checks (P1 single outages, P7 corridor loss)')
        p1d, p1s = C.p1(net, inp, ok, log=log)
        p7 = C.p7(net, inp)
    else:
        log('4/6 Outage checks skipped')

    fd, fs = None, None
    if not a.skip_feeder:
        log('5/6 Feeder study (rooftop solar and home batteries)')
        fd, fs = F.run(inp, log=log)
    else:
        log('5/6 Feeder study skipped')

    log('6/6 Costs and outputs')
    served_mwh_yr = bal.served_load_mw.sum() * h * yr
    cost_s, cost_d = K.estimate(inp, net, served_mwh_yr)
    write_outputs(a.outputs, inp, net, R, ok, p1d, p1s, p7, fd, fs, cost_s, cost_d, yr, every)
    log(f'Done in {(time.time() - T0) / 60:.1f} min. Results: {a.outputs}/TD_results.xlsx and {a.outputs}/summary.txt')


def coverage_report(od, inp, yr):
    """Load coverage before any network work: is every step served, and what does each source contribute?"""
    bal, src, ts, h = inp['balance'], inp['src'], inp['ts'], inp['step_h']
    E = lambda s: s.sum() * h * yr / 1e3
    btm_solar = [n for n, k in zip(src.name, src.kind) if k == 'residential_solar']
    net = bal.load_mw - (ts[btm_solar].sum(axis=1) if btm_solar else 0)
    short = bal.unserved_mw > 0.01
    rows = [('Annual load (GWh)', round(E(bal.load_mw), 1)), ('Peak load (MW)', round(bal.load_mw.max(), 1)),
            ('Supply submitted (GWh)', round(E(bal.supply_submitted_mw), 1)),
            ('Supply / load (energy)', f'{100 * bal.supply_submitted_mw.sum() / bal.load_mw.sum():.0f} %'),
            ('Steps with unserved load', int(short.sum())), ('Unserved energy (MWh)', round(E(bal.unserved_mw) * 1e3, 1)),
            ('Largest shortfall (MW)', round(bal.unserved_mw.max(), 1)),
            ('Wind/solar curtailed to balance (GWh)', round(E(bal.curtailed_mw), 1)),
            ('Storage charge/discharge adjusted (GWh)', round(E(bal.storage_adjusted_mw), 1))]
    if inp.get('dispatch_method'):
        rows.append(('Auto sources dispatched by', inp['dispatch_method']))
    if inp.get('extra_firm_needed_mw') is not None:
        rows.append(('Extra firm capacity needed to serve every hour (MW)', round(inp['extra_firm_needed_mw'], 1)))
    if btm_solar:
        rows += [('Peak load net of rooftop solar (MW)', round(net.max(), 1)),
                 ('Load net of rooftop solar (GWh)', round(E(net), 1))]
    S = pd.DataFrame(rows, columns=['metric', 'value'])
    S['status'] = ''
    S.loc[S.metric == 'Steps with unserved load', 'status'] = 'PASS' if not short.any() else 'CHECK'
    per = pd.DataFrame({'source': src.name, 'type': src.kind, 'mw': src.mw,
                        'GWh_per_yr': [round(E(ts[n]), 1) for n in src.name],
                        'share_of_load_%': [round(100 * ts[n].sum() / bal.load_mw.sum(), 1) for n in src.name],
                        'curtailed_GWh': [round(E(inp['curt_by_source'][n]), 1) if n in inp['curt_by_source'] else 0
                                          for n in src.name]})
    mon = (bal[['load_mw', 'supply_submitted_mw', 'unserved_mw', 'curtailed_mw']].groupby(bal.index.month).sum()
           * h / 1e3).round(2)
    mon.columns = ['load_GWh', 'supply_GWh', 'unserved_GWh', 'curtailed_GWh']
    with pd.ExcelWriter(os.path.join(od, 'TD_coverage.xlsx')) as xw:
        S.to_excel(xw, sheet_name='coverage', index=False)
        per.to_excel(xw, sheet_name='by_source', index=False)
        mon.to_excel(xw, sheet_name='by_month')
        bal.round(3).to_excel(xw, sheet_name='energy_balance')
        pd.DataFrame({'warning': inp['warnings'] or ['none']}).to_excel(xw, sheet_name='input_warnings', index=False)
    print(S.to_string(index=False)); print(); print(per.to_string(index=False))
    print(f'Coverage check written to {od}/TD_coverage.xlsx')


def corridor_table(ok):
    cors = sorted({c[2:].rsplit(' #', 1)[0] for c in ok.columns if c.startswith('P|')})
    out = {}
    for c in cors:
        P = ok[[k for k in ok.columns if k.startswith(f'P|{c} #')]].sum(axis=1)
        L = ok[[k for k in ok.columns if k.startswith(f'L|{c} #')]].max(axis=1)
        out[c] = (P, L)
    return out


def write_outputs(od, inp, net, R, ok, p1d, p1s, p7, fd, fs, cost_s, cost_d, yr, every):
    src, bal, h, X = inp['src'], inp['balance'], inp['step_h'], inp['X']
    E = lambda s: s.sum() * h * yr / 1e3                       # MW series (full resolution) -> GWh per year
    Em = lambda s: s.mean() * 8760 / 1e3                       # MW series (any sampling) -> GWh per year
    loss = ok.loss_line_mw + ok.loss_trafo_mw
    lines = [c for c in ok.columns if c.startswith('L|')]
    banks = [c for c in ok.columns if c.startswith('T|') and '138/12' in c]
    gsu = [c for c in ok.columns if c.startswith('T|GSU')]
    v138 = [c for c in ok.columns if c.startswith('V|') and c.endswith('138 kV')]
    v12 = [c for c in ok.columns if c.startswith('V|') and c.endswith('12 kV')]
    worst_line = ok[lines].max().idxmax()[2:] if lines else ''
    cort = corridor_table(ok)
    new_subs = [s for s in src.siting if s.startswith('NEW')]

    def status(cond):
        return 'PASS' if cond else 'CHECK'
    m = []
    add = lambda k, v, lim='', st='': m.append(dict(metric=k, value=v, limit=lim, status=st))
    days = len(bal) * h / 24
    add('Data period (days)', round(days, 1), '', '' if days >= 365 else 'energies scaled to a full year')
    add('Sources submitted', len(src))
    add('Annual load (GWh)', round(E(bal.load_mw), 1))
    add('Supply submitted (GWh)', round(E(bal.supply_submitted_mw), 1))
    add('Wind/solar curtailed to balance (GWh)', round(E(bal.curtailed_mw), 1))
    if E(bal.dispatch_reduced_mw) >= 0.05:
        add('Dispatchable/hydro turned down to balance (GWh)', round(E(bal.dispatch_reduced_mw), 1))
    if E(bal.storage_adjusted_mw) >= 0.05:
        add('Storage charge/discharge adjusted to balance (GWh)', round(E(bal.storage_adjusted_mw), 1), '0',
            'CHECK')
    add('Unserved energy (MWh)', round(E(bal.unserved_mw) * 1e3, 1), '0', status(bal.unserved_mw.max() < 0.01))
    add('Hours with unserved energy', int((bal.unserved_mw > 0.01).sum()), '0', status(bal.unserved_mw.max() < 0.01))
    if inp.get('dispatch_method'):
        add('Auto sources dispatched by', inp['dispatch_method'])
    if inp.get('extra_firm_needed_mw') is not None:
        add('Extra firm capacity needed to serve every hour (MW)', round(inp['extra_firm_needed_mw'], 1), '0',
            status(inp['extra_firm_needed_mw'] < 0.5))
    add('Substations modeled', len(inp['subs']))
    add('New substations added for sources', len(new_subs))
    add('Route miles of 138 kV line', round(float(inp['cor'].miles.sum()), 1))
    add('Power flows converged', f'{int(R.converged.sum()):,} of {len(R):,}', 'all', status(R.converged.all()))
    add('Network losses (GWh/yr)', round(Em(loss), 2))
    add('Network losses (% of load)', round(100 * Em(loss) / E(bal.served_load_mw), 2))
    add('Peak-hour losses (MW)', round(float(loss.max()), 2))
    mx = float(ok[lines].max().max()) if lines else 0
    add('Max circuit loading, normal (%)', round(mx, 1), '100', status(mx <= 100))
    add('Most loaded circuit', worst_line)
    if banks:
        bx = float(ok[banks].max().max())
        add('Max 138/12 kV bank loading (%)', round(bx, 1), '100', status(bx <= 100))
    if gsu:
        gx = float(ok[gsu].max().max())
        add('Max plant step-up transformer loading (%)', round(gx, 1), '100', status(gx <= 100))
    if v138:
        lo, hi = float(ok[v138].min().min()), float(ok[v138].max().max())
        add('138 kV voltage range (pu)', f'{lo:.3f} - {hi:.3f}', '0.95 - 1.05', status(lo >= 0.95 and hi <= 1.05))
        add('Hours any 138 kV bus outside 0.95-1.05 pu',
            int(((ok[v138].max(axis=1) > 1.05) | (ok[v138].min(axis=1) < 0.95)).sum()) * every)
    if v12:
        add('12 kV substation voltage range (pu)', f'{ok[v12].min().min():.3f} - {ok[v12].max().max():.3f}', '1.01 - 1.03')
    if p1s is not None:
        nf = int((p1s.result == 'FAIL').sum())
        add('Single outages (P1) failing', f'{nf} of {len(p1s)}', '0', status(nf == 0))
    if p7 is not None:
        nc = int((p7.result != 'PASS').sum())
        add('Corridor losses (P7) with a shortfall', f'{nc} of {len(p7)}', '0', status(nc == 0))
    if fd:
        add('Rooftop solar submitted (MW)', round(fd['rooftop_mw'], 1))
        add('Rooftop solar as % of system peak', round(fd['penetration_pct'], 1))
        lim = fd.get('hosting_limit_with_batteries_pct', fd['hosting_limit_solar_only_pct'])
        add('Feeder hosting limit (% of peak)', lim)
        add('Feeder hosting limit, system-wide (MW)', round(fd['hosting_limit_mw_system'], 1),
            '', status(fd['rooftop_mw'] <= fd['hosting_limit_mw_system']))
        if 'max_5min_voltage_change_pct' in fd:
            add('Feeder voltage change, sharpest 5-min solar swing (%)', round(fd['max_5min_voltage_change_pct'], 2),
                '3', status(fd['max_5min_voltage_change_pct'] <= 3))
            add('Feeder voltage change if all rooftop PV trips (%)', round(fd['voltage_change_if_all_rooftop_trips_pct'], 2),
                '3', status(fd['voltage_change_if_all_rooftop_trips_pct'] <= 3))
        if 'hours_over_1_05' in fd:
            add('Feeder hours above 1.05 pu at submitted rooftop solar', fd['hours_over_1_05'], '0',
                status(fd['hours_over_1_05'] == 0))
    b = cost_s.iloc[0]
    add('Transmission capital, base ($M)', round(b.total_musd, 0))
    add('Transmission cost, base ($/MWh of load)', round(b.usd_per_mwh, 1))
    add('Transmission capital, high CA case ($M)', round(cost_s.iloc[1].total_musd, 0))
    add('T&D O&M, base ($M per year)', round(b.om_musd_per_yr, 1))
    add('Capital + O&M, base ($/MWh of load)', round(b.total_usd_per_mwh, 1))
    S = pd.DataFrame(m)

    # inputs check table
    inc = src[['name', 'type', 'kind', 'mw', 'mwh', 'connection', 'bus_sub', 'siting']].copy()
    inc['submitted_GWh_per_yr'] = [round(E(inp['ts'][n]), 2) for n in src.name]
    inc['curtailed_GWh_per_yr'] = [round(E(inp['curt_by_source'][n]), 2) if n in inp['curt_by_source'] else 0
                                   for n in src.name]
    inc['capacity_factor_%'] = [round(100 * inp['ts'][n].clip(lower=0).mean() / mw, 1) if mw else np.nan
                                for n, mw in zip(src.name, src.mw)]
    inc = inc.rename(columns={'bus_sub': 'connected_at'})

    # hourly sheet
    Hh = pd.DataFrame(index=ok.index)
    Hh['served_load_mw'] = inp['served'].loc[ok.index]
    for n in src.name:
        Hh[f'{n} mw'] = X.loc[ok.index, n]
    for c, (P, L) in cort.items():
        Hh[f'{c} flow mw'] = P
        Hh[f'{c} max circuit loading %'] = L
    Hh['losses_mw'] = loss
    if v138:
        Hh['v138_min_pu'] = ok[v138].min(axis=1)
        Hh['v138_max_pu'] = ok[v138].max(axis=1)
    if banks:
        Hh['max_bank_loading_%'] = ok[banks].max(axis=1)
    cor_s = pd.DataFrame([dict(corridor=c, peak_flow_mw=round(float(P.abs().max()), 1),
                               energy_GWh_per_yr=round(Em(P.abs()), 1),
                               max_circuit_loading_pct=round(float(L.max()), 1)) for c, (P, L) in cort.items()])
    netw = inp['cor'].copy()

    with pd.ExcelWriter(os.path.join(od, 'TD_results.xlsx')) as xw:
        S.to_excel(xw, sheet_name='summary', index=False)
        pd.DataFrame({'warning': inp['warnings'] or ['none']}).to_excel(xw, sheet_name='input_warnings', index=False)
        inc.to_excel(xw, sheet_name='input_check', index=False)
        (bal * 1.0).round(3).to_excel(xw, sheet_name='energy_balance')
        cor_s.to_excel(xw, sheet_name='corridors', index=False)
        Hh.round(3).to_excel(xw, sheet_name='hourly')
        if p1s is not None:
            p1s.round(2).to_excel(xw, sheet_name='P1_single_outages', index=False)
            p1d.round(3).to_excel(xw, sheet_name='P1_detail', index=False)
        if p7 is not None:
            p7.round(2).to_excel(xw, sheet_name='P7_corridor_loss', index=False)
        if fd:
            pd.DataFrame([fd]).T.reset_index().rename(columns={'index': 'item', 0: 'value'}).to_excel(
                xw, sheet_name='feeder', index=False)
            fs.round(4).to_excel(xw, sheet_name='feeder_hosting_sweep', index=False)
        cost_s.round(2).to_excel(xw, sheet_name='costs', index=False)
        cost_d.round(2).to_excel(xw, sheet_name='cost_detail', index=False)
        netw.to_excel(xw, sheet_name='network_lines', index=False)
        inp['subs'].to_excel(xw, sheet_name='network_substations', index=False)
    with open(os.path.join(od, 'summary.txt'), 'w') as f:
        f.write('T&D model summary\n=================\n\n')
        f.write(S.to_string(index=False))
        f.write('\n\nInput warnings:\n' + ('\n'.join(f'- {w}' for w in inp['warnings']) or 'none') + '\n')
    figures(od, inp, ok, cort)
    print(S.to_string(index=False))


def figures(od, inp, ok, cort):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.family': 'sans-serif', 'font.size': 9, 'axes.spines.top': False,
                         'axes.spines.right': False, 'legend.frameon': False})
    subs, cor, src = inp['subs'].set_index('name'), inp['cor'], inp['src']
    fig, ax = plt.subplots(figsize=(7.5, 5.2))
    cmap = plt.get_cmap('Blues')
    for _, c in cor.iterrows():
        a, b = subs.loc[c['from']], subs.loc[c['to']]
        key = f"{c['from']}-{c['to']}"
        L = float(cort[key][1].max()) if key in cort else 0
        xs, ys = [a.lon, b.lon], [a.lat, b.lat]
        if 'via_lat' in c and pd.notna(c.get('via_lat')) and pd.notna(c.get('via_lon')):   # drawn route only
            xs, ys = [a.lon, c.via_lon, b.lon], [a.lat, c.via_lat, b.lat]
        ax.plot(xs, ys, color=cmap(0.35 + 0.65 * min(L, 100) / 100), lw=1.5 + int(c.circuits),
                solid_capstyle='round', zorder=1)
        short = float(c.miles) < 15
        ax.annotate(f"{c.miles:g} mi, peak {L:.0f}%" if short else f"{c.miles:g} mi\npeak {L:.0f}%",
                    ((xs[0] + xs[1]) / 2, (ys[0] + ys[1]) / 2), xytext=(8, 0) if short else (0, 0),
                    textcoords='offset points', fontsize=7, color='#52514e', ha='left' if short else 'center',
                    va='center', bbox=dict(fc='white', ec='none', alpha=0.8, pad=1))
    for n, s in subs.iterrows():
        lc = str(s.kind).lower() == 'load_center'
        ax.scatter(s.lon, s.lat, s=140 if lc else 70, marker='s' if lc else 'o',
                   color='#0b0b0b' if lc else '#2a78d6', zorder=3)
        here = src[src.bus_sub == n]
        lab = n + ''.join(f"\n{r['name']} {r.mw:g} MW" for _, r in here.iterrows())
        ax.annotate(lab, (s.lon, s.lat), xytext=(8, -10) if lc else (6, 6), textcoords='offset points', fontsize=7,
                    va='top' if lc else 'bottom', zorder=4)
    exc = inp.get('excluded')
    if exc is not None and len(exc):
        from matplotlib.patches import Ellipse
        for _, e in exc.iterrows():
            ax.add_patch(Ellipse((e.lon, e.lat), 2 * e.radius_mi / (69.17 * np.cos(np.radians(e.lat))),
                                 2 * e.radius_mi / 69.0, color='#d03b3b', alpha=0.15, lw=0, zorder=0))
            ax.annotate(f"{e['name']}\n(excluded)", (e.lon - e.radius_mi / (69.17 * np.cos(np.radians(e.lat))), e.lat),
                        xytext=(-4, 0), textcoords='offset points', fontsize=7, color='#b02a2a', ha='right', va='center')
    btm = src[src.connection == 'behind_meter']
    if len(btm):
        ax.text(0.01, 0.01, 'Behind the meter (spread over load centers): ' +
                ', '.join(f"{r['name']} {r.mw:g} MW" for _, r in btm.iterrows()), transform=ax.transAxes, fontsize=7,
                color='#52514e')
    ax.set_xlabel('Longitude'); ax.set_ylabel('Latitude')
    ax.set_title('Modeled 138 kV network (line shade = peak loading of one circuit)', fontsize=9, loc='left')
    ax.set_aspect(1 / np.cos(np.radians(subs.lat.mean())))
    lats, lons = list(subs.lat), list(subs.lon)
    if exc is not None and len(exc):
        lats += list(exc.lat); lons += list(exc.lon)
    cx, cy = (min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2
    xr = max(max(lons) - min(lons), 0.9); yr_ = max(max(lats) - min(lats), 0.55)   # keep a sensible map extent
    ax.set_xlim(cx - 0.62 * xr, cx + 0.72 * xr)
    ax.set_ylim(cy - 0.62 * yr_, cy + 0.62 * yr_)
    plt.tight_layout(); plt.savefig(os.path.join(od, 'network_map.png'), dpi=200); plt.close()

    fig, ax = plt.subplots(figsize=(7.5, 3.4))
    order = sorted(cort, key=lambda c: -cort[c][0].abs().max())
    for i, c in enumerate(order):
        f = np.sort(cort[c][0].abs().values)[::-1]
        ax.plot(np.linspace(0, 100, len(f)), f, lw=2.2 if i == 0 else 1.3, label=c,
                color='#2a78d6' if i == 0 else plt.get_cmap('Greys')(0.75 - 0.12 * i))
    ax.axhline(217, color='#d03b3b', ls='--', lw=1)
    ax.text(99, 221, 'rating of one circuit (217 MVA)', ha='right', fontsize=7.5, color='#52514e')
    ax.set_xlabel('Share of hours (%)'); ax.set_ylabel('Corridor flow, both circuits (MW)')
    ax.set_xlim(0, 100); ax.set_ylim(0, 240); ax.grid(True, color='#e4e3df', lw=0.6); ax.set_axisbelow(True)
    ax.legend(fontsize=7, loc='center right')
    plt.tight_layout(); plt.savefig(os.path.join(od, 'corridor_flows.png'), dpi=200); plt.close()


if __name__ == '__main__':
    main()
