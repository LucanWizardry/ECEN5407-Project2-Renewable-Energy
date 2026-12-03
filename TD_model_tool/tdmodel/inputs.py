"""Read, check and balance the group's input files.

Inputs (in the inputs/ folder, CSV or one Excel workbook TD_inputs.xlsx with the same sheet names):
  timeseries   first column = time (Pacific Standard Time), then one column per source plus 'load', in MW
  sources      one row per source column: name, type, mw, mwh, location, lat, lon, connection, substation
  substations  substations to model (load centers and generation hubs); add rows to add substations
  corridors    138 kV lines between substations (miles, circuits)
  places       look-up table of place names -> lat/lon (used when a source gives only a location name)
"""
import os, math, warnings
import numpy as np, pandas as pd

TYPE_ALIASES = {
    'solar': ['solar', 'pv', 'utility_solar', 'utility solar', 'community_solar', 'community solar', 'upv'],
    'wind': ['wind', 'wind_farm', 'wind farm'],
    'hydro': ['hydro', 'hydroelectric', 'run_of_river', 'run of river'],
    'storage': ['battery', 'storage', 'bess', 'pumped_storage', 'pumped storage', 'pumped_hydro', 'pumped hydro', 'psh'],
    'dispatchable': ['engine', 'engines', 'gas', 'rng', 'biogas', 'biomass', 'geothermal', 'thermal', 'fuel_cell',
                     'fuel cell', 'hydrogen', 'dispatchable'],
    'demand_response': ['dr', 'demand_response', 'demand response', 'load_shift', 'load shift', 'flexible load'],
    'residential_solar': ['residential_solar', 'residential solar', 'rooftop', 'rooftop_solar', 'rooftop solar', 'dpv',
                          'btm_solar', 'distributed solar', 'distributed_solar'],
    'home_battery': ['home_battery', 'home battery', 'residential_battery', 'residential battery', 'btm_battery'],
    'load': ['load', 'extra_load', 'ev', 'ev_load', 'electrification'],
}
CURTAILABLE = ('solar', 'wind', 'residential_solar')
MI_PER_KM = 1 / 1.609344
ROUTE_FACTOR = 1.2      # straight-line distance x 1.2 for line routing
ATTACH_MILES = 5.0      # a source within this straight-line distance of a substation connects to it


def canon_type(t):
    t = str(t).strip().lower()
    for k, al in TYPE_ALIASES.items():
        if t in al:
            return k
    raise ValueError(f"Unknown source type '{t}'. Use one of: {', '.join(sorted(sum(TYPE_ALIASES.values(), [])))}")


def miles(lat1, lon1, lat2, lon2):
    """Great-circle distance in miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a)) * MI_PER_KM


def _read(folder, name):
    xl = os.path.join(folder, 'TD_inputs.xlsx')
    if os.path.exists(xl):
        sheets = pd.ExcelFile(xl).sheet_names
        if name in sheets:
            return pd.read_excel(xl, sheet_name=name)
    p = os.path.join(folder, f'{name}.csv')
    if os.path.exists(p):
        return pd.read_csv(p)
    return None


def load_inputs(folder='inputs', keep_step=False, log=print):
    ts = _read(folder, 'timeseries')
    src = _read(folder, 'sources')
    subs = _read(folder, 'substations')
    cor = _read(folder, 'corridors')
    places = _read(folder, 'places')
    if ts is None or src is None:
        raise FileNotFoundError('inputs/timeseries.csv and inputs/sources.csv (or TD_inputs.xlsx) are required')
    warn = []

    # ---- time series
    tcol = ts.columns[0]
    ts[tcol] = pd.to_datetime(ts[tcol], errors='coerce')
    if ts[tcol].isna().any():
        raise ValueError(f"First column '{tcol}' must be date/time values")
    ts = ts.set_index(tcol).sort_index()
    ts.columns = [str(c).strip() for c in ts.columns]
    lc = [c for c in ts.columns if c.lower() == 'load']
    if not lc:
        raise ValueError("timeseries needs a column named 'load' (system load in MW)")
    ts = ts.rename(columns={lc[0]: 'load'})
    ts = ts.apply(pd.to_numeric, errors='coerce')
    if ts.isna().any().any():
        n = int(ts.isna().sum().sum())
        warn.append(f'{n} blank or non-numeric values in timeseries were set to 0')
        ts = ts.fillna(0.0)
    step_h = pd.Series(ts.index).diff().median().total_seconds() / 3600
    ts_raw = ts.copy() if step_h < 0.99 else None      # kept for the 5-minute feeder check
    if step_h < 0.99 and not keep_step:
        log(f'  time step is {step_h * 60:.0f} min -> averaging to hourly (use --keep-step to run every step)')
        ts = ts.resample('h').mean().dropna(how='all')
        step_h = 1.0
    log(f'  time series: {len(ts):,} steps of {step_h:g} h, {ts.index[0]} to {ts.index[-1]}')

    # ---- sources
    src.columns = [str(c).strip().lower() for c in src.columns]
    for c in ['mwh', 'location', 'lat', 'lon', 'connection', 'substation', 'grid_forming', 'dispatch', 'efficiency',
              'reserve_mwh', 'grid_mw', 'notes']:
        if c not in src:
            src[c] = np.nan
    src['name'] = src['name'].astype(str).str.strip()
    src['kind'] = src['type'].apply(canon_type)
    src['mw'] = pd.to_numeric(src['mw'], errors='coerce')
    src['mwh'] = pd.to_numeric(src['mwh'], errors='coerce')
    src['nameplate_mw'] = src['mw']
    gm = pd.to_numeric(src['grid_mw'], errors='coerce')
    lim = gm.notna() & (gm < src['mw'])
    for n, a_, b_ in zip(src.name[lim], src.mw[lim], gm[lim]):
        warn.append(f'{n}: connected at {b_:g} MW of its {a_:g} MW nameplate (grid_mw)')
    src.loc[lim, 'mw'] = gm[lim]
    src['auto'] = src.dispatch.astype(str).str.strip().str.lower().isin(['auto', 'yes', 'true']) & \
        src.kind.isin(['storage', 'dispatchable', 'hydro', 'demand_response'])
    for n in src.name[src.auto]:                 # 'auto' sources are dispatched by the tool; no column needed
        if pd.isna(src.loc[src.name == n, 'mw']).any():
            raise ValueError(f"{n}: dispatch = auto needs a size in mw")
        ts[n] = 0.0
        if ts_raw is not None:
            ts_raw[n] = 0.0
    missing = [n for n in src.name if n not in ts.columns]
    if missing:
        raise ValueError(f'Sources with no matching timeseries column: {missing}')
    extra = [c for c in ts.columns if c != 'load' and c not in set(src.name)]
    if extra:
        warn.append(f'timeseries columns not in the source list were ignored: {extra}')
    for i, r in src.iterrows():
        if pd.isna(r.mw) or r.mw <= 0:
            src.at[i, 'mw'] = float(ts[r['name']].abs().max())
            warn.append(f"{r['name']}: no size given, used its maximum output {src.at[i, 'mw']:.1f} MW")
        if r.kind == 'storage' and pd.isna(r.mwh):
            src.at[i, 'mwh'] = 4 * src.at[i, 'mw']
            warn.append(f"{r['name']}: no MWh given, assumed 4 hours ({src.at[i, 'mwh']:.0f} MWh)")
        conn = str(r.connection).strip().lower() if pd.notna(r.connection) else ''
        if r.kind in ('residential_solar', 'home_battery', 'demand_response', 'load'):
            conn = 'behind_meter' if conn in ('', 'nan', 'behind_meter', 'behind the meter', 'btm', 'rooftop') else conn
        elif conn in ('', 'nan'):
            conn = 'transmission'
        conn = {'feeder': 'distribution', '12 kv': 'distribution', '12kv': 'distribution', 'btm': 'behind_meter',
                'behind the meter': 'behind_meter'}.get(conn, conn)
        if conn not in ('transmission', 'distribution', 'behind_meter'):
            warn.append(f"{r['name']}: connection '{conn}' not recognised, treated as transmission")
            conn = 'transmission'
        src.at[i, 'connection'] = conn
        over = ts[r['name']].abs().max() - src.at[i, 'mw']
        if over > 0.02 * src.at[i, 'mw'] + 0.1:
            warn.append(f"{r['name']}: output reaches {ts[r['name']].abs().max():.1f} MW, above its {src.at[i, 'mw']:.1f} MW size")

    # ---- substations, corridors, places
    subs.columns = [str(c).strip().lower() for c in subs.columns]
    subs['name'] = subs['name'].astype(str).str.strip()
    for c, d in [('load_share', 0.0), ('banks', 3), ('bank_mva', 28.0), ('existing', 'no')]:
        if c not in subs:
            subs[c] = d
    subs['load_share'] = pd.to_numeric(subs['load_share'], errors='coerce').fillna(0.0)
    is_lc = subs.kind.astype(str).str.lower() == 'load_center'
    subs['banks'] = pd.to_numeric(subs['banks'], errors='coerce').fillna(3).where(is_lc, 0).astype(int)
    if 'reactor_mvar' not in subs:
        subs['reactor_mvar'] = 0.0
    subs['reactor_mvar'] = pd.to_numeric(subs['reactor_mvar'], errors='coerce').fillna(0.0)
    subs['bank_mva'] = pd.to_numeric(subs['bank_mva'], errors='coerce').fillna(28.0)
    lcs = subs[subs.kind.str.lower() == 'load_center']
    if lcs.empty:
        raise ValueError('substations needs at least one row with kind = load_center')
    tot = lcs.load_share.sum()
    if abs(tot - 1) > 1e-3:
        warn.append(f'load_share of load centers summed to {tot:.2f}; rescaled to 1')
        subs.loc[lcs.index, 'load_share'] = lcs.load_share / (tot if tot > 0 else len(lcs)) if tot > 0 else 1 / len(lcs)
    cor = cor if cor is not None else pd.DataFrame(columns=['from', 'to', 'miles', 'circuits', 'existing'])
    cor.columns = [str(c).strip().lower() for c in cor.columns]
    if 'existing' not in cor:
        cor['existing'] = 'no'
    places = places if places is not None else pd.DataFrame(columns=['place', 'lat', 'lon'])
    places.columns = [str(c).strip().lower() for c in places.columns]
    pl = {str(p).strip().lower(): (float(a), float(o)) for p, a, o in zip(places.place, places.lat, places.lon)}

    # ---- place each transmission source on a substation (add substations/corridors where needed)
    subs = subs.reset_index(drop=True)
    cor = cor.reset_index(drop=True)
    sub_names = {n.lower(): n for n in subs.name}
    src['bus_sub'] = ''
    src['siting'] = ''
    for i, r in src.iterrows():
        if r.connection == 'behind_meter':
            src.at[i, 'siting'] = 'spread over load centers by load share'
            continue
        lat, lon = r.lat, r.lon
        if pd.notna(r.substation) and str(r.substation).strip().lower() in sub_names:
            src.at[i, 'bus_sub'] = sub_names[str(r.substation).strip().lower()]
            src.at[i, 'siting'] = 'substation named in source list'
            continue
        if (pd.isna(lat) or pd.isna(lon)) and pd.notna(r.location):
            key = str(r.location).strip().lower()
            if key in sub_names:
                src.at[i, 'bus_sub'] = sub_names[key]
                src.at[i, 'siting'] = 'location matches a substation'
                continue
            hit = pl.get(key) or next((v for k, v in pl.items() if key in k or k in key), None)
            if hit:
                lat, lon = hit
        cand = subs if r.connection == 'transmission' else subs[subs.kind.str.lower() == 'load_center']
        if pd.isna(lat) or pd.isna(lon):
            big = cand.sort_values('load_share', ascending=False).iloc[0]['name']
            src.at[i, 'bus_sub'] = big
            src.at[i, 'siting'] = 'NO LOCATION: placed at the main load center (add lat/lon or a place name)'
            warn.append(f"{r['name']}: no usable location; placed at {big}. Add lat/lon, a place name or a substation.")
            continue
        d = cand.apply(lambda s: miles(lat, lon, s.lat, s.lon), axis=1)
        j = d.idxmin()
        if r.connection == 'distribution' or d[j] <= ATTACH_MILES:
            src.at[i, 'bus_sub'] = cand.at[j, 'name']
            src.at[i, 'siting'] = f'{d[j]:.1f} mi from {cand.at[j, "name"]}'
            continue
        # new substation at the source, tied to the nearest existing substation by a 138 kV double circuit
        new = f"{str(r.location if pd.notna(r.location) else r['name']).strip()} sub"
        k = 2
        while new.lower() in sub_names:
            new = f'{new} {k}'; k += 1
        subs.loc[len(subs)] = {**{c: np.nan for c in subs.columns},
                               **dict(name=new, kind='generation', lat=lat, lon=lon, load_share=0.0, banks=0,
                                      bank_mva=0.0, existing='no', reactor_mvar=0.0)}
        sub_names[new.lower()] = new
        m = round(d[j] * ROUTE_FACTOR, 1)
        cor.loc[len(cor)] = {'from': new, 'to': cand.at[j, 'name'], 'miles': m, 'circuits': 2, 'existing': 'no'}
        src.at[i, 'bus_sub'] = new
        src.at[i, 'siting'] = f'NEW substation, {m} mi double-circuit line to {cand.at[j, "name"]}'
        warn.append(f"{r['name']}: added substation '{new}' and a {m}-mile line to {cand.at[j, 'name']}")
    # areas the project may not use (e.g. MCAS Miramar): warn if a source or substation sits inside one
    exc = _read(folder, 'excluded_areas')
    if exc is not None and len(exc):
        exc.columns = [str(c).strip().lower() for c in exc.columns]
        pts = [(f"substation {r['name']}", r.lat, r.lon) for _, r in subs.iterrows()]
        for _, r in src.iterrows():
            sub = subs[subs.name == r.bus_sub]
            if r.connection != 'behind_meter' and len(sub):
                pts.append((r['name'], sub.lat.iloc[0], sub.lon.iloc[0]))
        for _, e in exc.iterrows():
            for n, la, lo in pts:
                if pd.notna(la) and miles(la, lo, e.lat, e.lon) <= e.radius_mi:
                    warn.append(f"{n} is inside the excluded area '{e['name']}'. Move it.")
    return dict(ts=ts, ts_raw=ts_raw, src=src, subs=subs, cor=cor, step_h=step_h, warnings=warn, excluded=exc)


def _schedule_lp(net, h, store, firm, flex, extra_firm=False):
    """Year-ahead schedule (perfect foresight) with HiGHS: minimise unserved energy, then firm-plant energy, then
    demand response. store = [(name, MW, MWh, one-way eff)], firm/flex = [(name, MW)].
    extra_firm=True adds one firm unit of free size and minimises its capacity (sizing mode)."""
    import scipy.sparse as sp
    from scipy.optimize import linprog
    T = len(net)
    k = np.arange(T)
    blocks, cost, bounds = {}, [], []

    def add(key, c, b):
        blocks[key] = len(cost) + k
        cost.extend([c] * T); bounds.extend([b] * T)
    for n, P, E, eta, R in store:
        add(('ch', n), 0.01, (0, P)); add(('dis', n), 0.01, (0, P)); add(('soc', n), 0.0, (R, E))
    for n, P in firm:
        add(('g', n), 1.0, (0, P))
    for n, P in flex:
        add(('dr', n), 50.0, (0, P))
    add(('extra',), 1.0, (0, None)) if extra_firm else None
    add(('u',), 1e4, (0, 0 if extra_firm else None)); add(('spill',), 0.0, (0, None))
    icap = None
    if extra_firm:
        icap = len(cost); cost.append(1e6); bounds.append((0, None))
    nv = len(cost)
    rows, cols, vals = [], [], []

    def put(r, idx, v):
        rows.append(r); cols.append(idx); vals.append(np.full(T, v, float))
    # power balance
    for n, *_ in store:
        put(k, blocks[('dis', n)], 1); put(k, blocks[('ch', n)], -1)
    for n, _ in firm:
        put(k, blocks[('g', n)], 1)
    for n, _ in flex:
        put(k, blocks[('dr', n)], 1)
    if extra_firm:
        put(k, blocks[('extra',)], 1)
    put(k, blocks[('u',)], 1); put(k, blocks[('spill',)], -1)
    beq = [np.asarray(net, float)]
    # state of charge (cyclic over the year)
    r0 = T
    for j, (n, P, E, eta, R) in enumerate(store):
        r = r0 + j * T + k
        put(r, blocks[('soc', n)], 1); put(r, blocks[('soc', n)][(k - 1) % T], -1)
        put(r, blocks[('ch', n)], -eta * h); put(r, blocks[('dis', n)], h / eta)
        beq.append(np.zeros(T))
    neq = T * (1 + len(store))
    Aeq = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(neq, nv))
    A_ub = b_ub = None
    if extra_firm:
        A_ub = sp.csr_matrix((np.r_[np.ones(T), -np.ones(T)], (np.r_[k, k], np.r_[blocks[('extra',)], np.full(T, icap)])),
                             shape=(T, nv))
        b_ub = np.zeros(T)
    res = linprog(np.array(cost), A_ub=A_ub, b_ub=b_ub, A_eq=Aeq, b_eq=np.concatenate(beq), bounds=bounds,
                  method='highs')
    if res.status != 0:
        raise RuntimeError(res.message)
    x = res.x
    out = {n: x[blocks[('dis', n)]] - x[blocks[('ch', n)]] for n, *_ in store}
    out.update({n: x[blocks[('g', n)]] for n, _ in firm})
    out.update({n: x[blocks[('dr', n)]] for n, _ in flex})
    socs = {n: x[blocks[('soc', n)]] for n, *_ in store}
    return out, socs, (x[icap] if extra_firm else None)


LOSS_PER_MILE = 0.0005   # schedule only: one-way line loss per route mile to the city (~70 MW on one 138 kV circuit)


def _miles_to_load(inp):
    """Shortest route miles from every substation to the nearest load center over the corridors (Dijkstra)."""
    import heapq
    subs, cor = inp['subs'], inp['cor']
    g = {}
    for _, c in cor.iterrows():
        g.setdefault(c['from'], []).append((c['to'], float(c.miles)))
        g.setdefault(c['to'], []).append((c['from'], float(c.miles)))
    dist = {n: 0.0 for n in subs.name[subs.kind.str.lower() == 'load_center']}
    q = [(0.0, n) for n in dist]
    while q:
        d, n = heapq.heappop(q)
        if d > dist.get(n, 1e9):
            continue
        for m, w in g.get(n, []):
            if d + w < dist.get(m, 1e9):
                dist[m] = d + w
                heapq.heappush(q, (d + w, m))
    return dist


def _auto_units(inp):
    """Units the schedule dispatches. Storage efficiency is reduced by an estimate of the line losses between the
    store and the city, so the schedule uses nearby storage first (the AC power flow then computes the real losses)."""
    src = inp['src']
    a = src[src.auto]
    st = a[a.kind == 'storage']
    dist = _miles_to_load(inp)
    store = [(n, P, E, (float(e) if pd.notna(e) and 0 < float(e) <= 1 else 0.9) ** 0.5
              * (1 - LOSS_PER_MILE * (dist.get(bs, 0.0) if conn == 'transmission' else 0.0)),
              min(float(r), E) if pd.notna(r) else 0.0)
             for n, P, E, e, r, bs, conn in zip(st.name, st.mw, st.mwh, st.efficiency,
                                                pd.to_numeric(st.reserve_mwh, errors='coerce'), st.bus_sub, st.connection)]
    firm = [(n, mw) for n, mw, k in zip(a.name, a.mw, a.kind) if k in ('dispatchable', 'hydro')]
    flex = [(n, mw) for n, mw, k in zip(a.name, a.mw, a.kind) if k == 'demand_response']
    return a, store, firm, flex


def auto_dispatch(inp, load, gen_cols):
    """Dispatch sources marked dispatch = auto against the net load of everything else.
    Default: a year-ahead schedule (linear program, perfect foresight) that keeps storage for the hours that need
    it, then uses firm plants and hydro, then demand response, to minimise unserved energy. This is how a reservoir
    or long-duration store would be run with forecasts. inp['greedy'] = True uses a simple rule instead (charge any
    surplus, discharge into any shortfall), which shows the risk of running storage without forecasts."""
    ts, h = inp['ts'], inp['step_h']
    a, store, firm, flex = _auto_units(inp)
    if a.empty:
        return
    fixed = [n for n in gen_cols if n not in set(a.name)]
    net = (load - ts[fixed].sum(axis=1)).values               # + shortfall, - surplus (MW)
    out = socs = None
    if not inp.get('greedy'):
        try:
            out, socs, _ = _schedule_lp(net, h, store, firm, flex)
            inp['dispatch_method'] = 'year-ahead schedule (linear program)'
        except Exception as e:                                 # no scipy or solver trouble: fall back to the rule
            inp['warnings'].append(f'year-ahead schedule failed ({e}); used the simple rule instead')
    if out is None:
        inp['dispatch_method'] = 'simple rule (no forecasts)'
        out = {n: np.zeros(len(net)) for n in a.name}
        soc = {n: max(0.5 * E, R) for n, P, E, eta, R in store}
        socs = {n: np.zeros(len(net)) for n, *_ in store}
                # Group all seven utility batteries
        batteries = [
            s for s in store
            if s[0] != "San Vicente pumped storage"
        ]

        # Keep pumped hydro separate
        other_storage = [
            s for s in store
            if s[0] == "San Vicente pumped storage"
        ]

        print("ACTIVE BESS FLEET:", [s[0] for s in batteries])

        for t in range(len(net)):
            x = float(net[t])

            # All utility batteries respond together to net load
            if batteries and abs(x) > 1e-9:
                if x < 0:
                    # Available charging power
                    limits = {
                        n: max(0, min(P, (E - soc[n]) / (eta * h)))
                        for n, P, E, eta, R in batteries
                    }
                else:
                    # Available discharging power
                    limits = {
                        n: max(0, min(P, (soc[n] - R) * eta / h))
                        for n, P, E, eta, R in batteries
                    }

                fleet_limit = sum(limits.values())

                if fleet_limit > 1e-9:
                    power = min(abs(x), fleet_limit)

                    for n, P, E, eta, R in batteries:
                        p = power * limits[n] / fleet_limit

                        if x < 0:
                            out[n][t] = -p
                            soc[n] += eta * p * h
                        else:
                            out[n][t] = p
                            soc[n] -= p * h / eta

                    x += power if x < 0 else -power

            # Pumped hydro handles the remaining imbalance
            for n, P, E, eta, R in other_storage:
                if x < -1e-9:
                    p = max(0, min(-x, P, (E - soc[n]) / (eta * h)))
                    soc[n] += eta * p * h
                    out[n][t] = -p
                    x += p

                elif x > 1e-9:
                    p = max(0, min(x, P, (soc[n] - R) * eta / h))
                    soc[n] -= p * h / eta
                    out[n][t] = p
                    x -= p

            for n, P, E, eta, R in store:
                socs[n][t] = soc[n]
            for n, P in firm + flex:
                if x > 0:
                    g = min(x, P); out[n][t] = g; x -= g
    for n in a.name:
        ts[n] = out[n]
    inp['soc'] = pd.DataFrame(socs, index=ts.index)
    # sizing: extra firm capacity that would serve every hour with this storage
    try:
        _, _, extra = _schedule_lp(net, h, store, firm, flex, extra_firm=True)
        inp['extra_firm_needed_mw'] = float(extra)
    except Exception:
        inp['extra_firm_needed_mw'] = None


def balance(inp):
    """Make supply equal load in every step, because the workstreams' files are produced separately.
    Surplus: curtail utility wind/solar, then rooftop solar, then turn down dispatchable plants and hydro, then
    storage discharge. Shortfall: reduce storage charging, then report the rest as unserved load."""
    ts, src = inp['ts'], inp['src']
    gen_cols = [n for n, k in zip(src.name, src.kind) if k != 'load']
    extra_load = [n for n, k in zip(src.name, src.kind) if k == 'load']
    load = ts['load'] + (ts[extra_load].sum(axis=1) if extra_load else 0.0)
    auto_dispatch(inp, load, gen_cols)
    X = ts[gen_cols].copy()
    supply = X.sum(axis=1)
    cols_of = lambda kinds: [n for n, k in zip(src.name, src.kind) if k in kinds and n in X]
    curt = pd.DataFrame(0.0, index=ts.index, columns=gen_cols)      # energy taken off each source (MW)

    def take(cols, need, positive=True):
        """Reduce the positive (or, for charging, the negative) part of cols pro rata to cover need (MW)."""
        if not cols:
            return need
        avail = X[cols].clip(lower=0) if positive else (-X[cols]).clip(lower=0)
        frac = (need / avail.sum(axis=1).replace(0, np.nan)).fillna(0).clip(0, 1)
        cut = avail.mul(frac, axis=0)
        if positive:
            X[cols] = X[cols] - cut
        else:
            X[cols] = X[cols] + cut
        curt[cols] += cut
        return (need - cut.sum(axis=1)).clip(lower=0)

    surplus = (supply - load).clip(lower=0)
    surplus = take(cols_of(('solar', 'wind')), surplus)
    surplus = take(cols_of(('residential_solar',)), surplus)
    vre_curt = curt.sum(axis=1).copy()
    surplus = take(cols_of(('dispatchable', 'hydro')), surplus)
    disp_cut = curt.sum(axis=1) - vre_curt
    surplus = take(cols_of(('storage',)), surplus)
    deficit = (load - X.sum(axis=1)).clip(lower=0)
    deficit = take(cols_of(('storage', 'home_battery')), deficit, positive=False)
    stor_adj = curt.sum(axis=1) - vre_curt - disp_cut
    shed = deficit.where(deficit > 0.01, 0.0)                 # ignore rounding noise in the submitted files
    served = load - shed
    bal = pd.DataFrame({'load_mw': load, 'supply_submitted_mw': supply, 'curtailed_mw': vre_curt,
                        'dispatch_reduced_mw': disp_cut, 'storage_adjusted_mw': stor_adj, 'unserved_mw': shed,
                        'surplus_left_mw': (X.sum(axis=1) - served).clip(lower=0), 'served_load_mw': served},
                       index=ts.index)
    for n, v in (inp.get('soc') if inp.get('soc') is not None else pd.DataFrame()).items():
        bal[f'state_of_charge_{n}_mwh'] = v
    inp['X'] = X                 # balanced output of every source (MW, storage + discharge / - charge)
    inp['served'] = served
    inp['balance'] = bal
    inp['curt_by_source'] = curt
    return inp
