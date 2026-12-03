"""Rooftop solar and home-battery hosting on a representative 12 kV feeder.

Feeder: IEEE 33-bus radial test feeder (Baran & Wu 1989), 12.66 kV, 3.7 MW peak, loaded with the group's load
shape. Rooftop PV is spread over the feeder in proportion to load, so feeder penetration = rooftop MW / system peak.
Hosting capacity = largest penetration with no hour above ANSI C84.1 Range A (1.05 pu) or a wire's rating.
"""
import copy, warnings
import numpy as np, pandas as pd, pandapower as pp, pandapower.networks as pn

warnings.filterwarnings('ignore')
V_MAX, V_SUB = 1.05, 1.02
TRUNK_KA, LATERAL_KA = 0.53, 0.23           # 336.4 kcmil trunk, 1/0 ACSR laterals
BAT_P, BAT_E, ETA = 0.7, 2.0, 0.9 ** 0.5    # built-in home battery per kW of PV; one-way efficiency


def _feeder():
    net = pn.case33bw()
    net.line['max_i_ka'] = [TRUNK_KA if i < 17 else LATERAL_KA for i in net.line.index]
    net.ext_grid['vm_pu'] = V_SUB
    net.load['p_peak'] = net.load.p_mw.copy()
    net.load['q_peak'] = net.load.q_mvar.copy()
    for _, r in net.load.iterrows():
        pp.create_sgen(net, r.bus, p_mw=0.0, q_mvar=0.0, name=f'PV {r.bus}')
    return net


NET = _feeder()
PEAK = NET.load.p_peak.sum()
SHARE = (NET.load.p_peak / PEAK).values
QR = (NET.load.q_peak / NET.load.p_peak).values


def _builtin_battery(LN, PV, pv_kw):
    load = np.outer(LN, NET.load.p_peak.values)
    gen = np.outer(PV, pv_kw)
    pmax, emax = BAT_P * pv_kw, BAT_E * pv_kw
    soc = 0.5 * emax
    bat = np.zeros_like(load)
    for t in range(len(LN)):
        s = gen[t] - load[t]
        ch = np.minimum(np.clip(s, 0, pmax), (emax - soc) / ETA)
        dis = np.minimum(np.clip(-s, 0, pmax), soc * ETA)
        soc = soc + ch * ETA - dis / ETA
        bat[t] = dis - ch
    return bat


def evaluate(LN, PV, pen, bat_per_kw=None, builtin_battery=False, hours=None):
    """bat_per_kw: submitted home-battery net output per kW of rooftop PV (+ discharge), one value per step."""
    net = copy.deepcopy(NET)
    pv_kw = pen * PEAK * SHARE
    load = np.outer(LN, NET.load.p_peak.values)
    pinj = np.outer(PV, pv_kw)
    if bat_per_kw is not None:
        pinj = pinj + np.outer(bat_per_kw, pv_kw)
    elif builtin_battery:
        pinj = pinj + _builtin_battery(LN, PV, pv_kw)
    if hours is None:
        hours = np.arange(len(LN))
    res = []
    first = True
    for t in hours:
        p_s = np.clip(pinj[t], 0, None)
        p_l = load[t] - np.clip(pinj[t], None, 0)
        net.load['p_mw'] = p_l
        net.load['q_mvar'] = p_l * QR
        net.sgen['p_mw'] = p_s
        pp.runpp(net, numba=True, init='auto' if first else 'results')
        first = False
        res.append(dict(t=int(t), vmax=net.res_bus.vm_pu.max(), vmin=net.res_bus.vm_pu.min(),
                        lmax=net.res_line.loading_percent.max(), head_p=net.res_ext_grid.p_mw.iloc[0],
                        loss=net.res_line.pl_mw.sum()))
    return pd.DataFrame(res), pinj, load


def hosting(LN, PV, bat_per_kw=None, builtin_battery=False, step=0.1, top=3.0):
    rows, limit = [], None
    for pen in np.arange(step, top + 1e-9, step):
        pv_kw = pen * PEAK * SHARE
        pinj = np.outer(PV, pv_kw)
        if bat_per_kw is not None:
            pinj = pinj + np.outer(bat_per_kw, pv_kw)
        elif builtin_battery:
            pinj = pinj + _builtin_battery(LN, PV, pv_kw)
        exp = (pinj - np.outer(LN, NET.load.p_peak.values)).sum(axis=1)
        hrs = np.argsort(exp)[-120:]                 # screen the 120 steps with the largest net export
        r, _, _ = evaluate(LN, PV, pen, bat_per_kw, builtin_battery, hours=hrs)
        ok = (r.vmax.max() <= V_MAX) and (r.lmax.max() <= 100)
        rows.append(dict(penetration_pct=round(100 * pen), vmax_pu=r.vmax.max(), max_wire_loading_pct=r.lmax.max(),
                         ok=ok))
        if ok:
            limit = round(100 * pen)
        else:
            break
    return (limit if limit is not None else 0), pd.DataFrame(rows)


FLUCT_LIMIT = 3.0   # % voltage change; the voltage-fluctuation screen used in California ICA studies


def fluctuation(inp, pen, rs_names, rooftop_mw, n_days=10):
    """5-minute check: voltage change between consecutive 5-minute steps on the days with the sharpest
    rooftop-solar swings, and the change if all rooftop PV trips at the sunniest step (substation fixed)."""
    raw = inp.get('ts_raw')
    if raw is None or rooftop_mw <= 0:
        return {}
    pv5 = (raw[rs_names].clip(lower=0).sum(axis=1) / rooftop_mw)
    hourly = inp['ts']['load']
    load5 = hourly.reindex(hourly.index.union(raw.index)).interpolate('time').reindex(raw.index).bfill().ffill()
    LN5 = (load5 / hourly.max()).values
    ramp = pv5.diff().abs()
    days = ramp.groupby(ramp.index.normalize()).max().nlargest(n_days).index
    net = copy.deepcopy(NET)
    pv_kw = pen * PEAK * SHARE
    worst, worst_day, first = 0.0, None, True
    for d in days:
        idx = np.where(raw.index.normalize() == d)[0]
        prev = None
        for t in idx:
            p_l = LN5[t] * NET.load.p_peak.values
            net.load['p_mw'] = p_l
            net.load['q_mvar'] = p_l * QR
            net.sgen['p_mw'] = pv5.values[t] * pv_kw
            pp.runpp(net, numba=True, init='auto' if first else 'results')
            first = False
            v = net.res_bus.vm_pu.values.copy()
            if prev is not None:
                dv = 100 * np.abs(v - prev).max()
                if dv > worst:
                    worst, worst_day = dv, d
            prev = v
    # sudden loss of all rooftop PV at the sunniest step
    t = int(np.argmax(pv5.values))
    p_l = LN5[t] * NET.load.p_peak.values
    net.load['p_mw'] = p_l
    net.load['q_mvar'] = p_l * QR
    net.sgen['p_mw'] = pv5.values[t] * pv_kw
    pp.runpp(net, numba=True)
    v1 = net.res_bus.vm_pu.values.copy()
    net.sgen['p_mw'] = 0.0
    pp.runpp(net, numba=True)
    trip = 100 * np.abs(v1 - net.res_bus.vm_pu.values).max()
    return dict(fluct_days_checked=len(days), fluct_steps=int(sum((raw.index.normalize() == d).sum() for d in days)),
                max_5min_voltage_change_pct=worst, worst_day=str(worst_day.date()) if worst_day is not None else '',
                max_5min_rooftop_swing_pct_of_size=float(100 * ramp.max()),
                voltage_change_if_all_rooftop_trips_pct=trip)


def run(inp, log=print):
    """Feeder study for the submitted rooftop solar (and home batteries, if any)."""
    src, X, ts = inp['src'], inp['X'], inp['ts']
    LN = (ts['load'] / ts['load'].max()).values
    peak = float(inp['served'].max())
    rs = src[src.kind == 'residential_solar']
    hb = src[src.kind == 'home_battery']
    rooftop_mw = float(rs.mw.sum())
    if rooftop_mw > 0:
        PV = (ts[rs.name].clip(lower=0).sum(axis=1) / rooftop_mw).values
    else:
        ref = pd.read_csv('reference/rooftop_pv_profile_2012.csv')['rooftop_pv_per_kw'].values
        PV = np.resize(ref, len(LN))
    bat = (ts[hb.name].sum(axis=1) / rooftop_mw).values if (len(hb) and rooftop_mw > 0) else None
    pen = rooftop_mw / peak if peak > 0 else 0.0
    out = dict(rooftop_mw=rooftop_mw, system_peak_mw=peak, penetration_pct=100 * pen,
               home_battery_mw=float(hb.mw.sum()) if len(hb) else 0.0)
    log('    hosting limit, rooftop solar only')
    out['hosting_limit_solar_only_pct'], sweep = hosting(LN, PV)
    sweep['case'] = 'solar only'
    sweeps = [sweep]
    if bat is not None:
        log('    hosting limit, with the submitted home-battery dispatch')
        out['hosting_limit_with_batteries_pct'], s2 = hosting(LN, PV, bat_per_kw=bat)
        s2['case'] = 'with submitted home batteries'
        sweeps.append(s2)
    out['hosting_limit_mw_system'] = out.get('hosting_limit_with_batteries_pct',
                                             out['hosting_limit_solar_only_pct']) / 100 * peak
    if rooftop_mw > 0:
        log(f'    feeder run over all {len(LN):,} steps at {100 * pen:.0f}% penetration')
        r, pinj, load = evaluate(LN, PV, pen, bat_per_kw=bat)
        e_load = load.sum()
        out.update(vmax_pu=r.vmax.max(), hours_over_1_05=int((r.vmax > V_MAX).sum()),
                   max_wire_loading_pct=r.lmax.max(), backfeed_hours=int((r.head_p < 0).sum()),
                   max_backfeed_share_of_feeder_peak=float(-r.head_p.min() / PEAK) if r.head_p.min() < 0 else 0.0,
                   feeder_losses_pct=100 * r.loss.sum() / e_load)
        lim = out['hosting_limit_mw_system']
        out['result'] = 'PASS' if out['hours_over_1_05'] == 0 and out['max_wire_loading_pct'] <= 100 else 'CHECK'
        out['headroom_mw'] = lim - rooftop_mw
        if inp.get('ts_raw') is not None:
            log('    5-minute voltage-fluctuation check (sharpest rooftop-solar days)')
            fl = fluctuation(inp, pen, list(rs.name), rooftop_mw)
            out.update(fl)
            if fl and max(fl['max_5min_voltage_change_pct'], fl['voltage_change_if_all_rooftop_trips_pct']) > FLUCT_LIMIT:
                out['result'] = 'CHECK'

    else:
        out['result'] = 'no rooftop solar submitted'
    return out, pd.concat(sweeps, ignore_index=True)
