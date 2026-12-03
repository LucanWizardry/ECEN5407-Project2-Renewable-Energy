"""Turn the workstreams' files into one 5-minute 2012 time series for the T&D tool.
The SAM files are 2012 weather with Feb 29 dropped (365 days). The residential PV file is a 365-day year labeled
2022; its values are used as they are, placed on the same calendar dates. Feb 29 is filled with a copy of Feb 28."""
import os, sys, numpy as np, pandas as pd
D = sys.argv[1] if len(sys.argv) > 1 else '.'          # folder with the workstream files
OUT = sys.argv[2] if len(sys.argv) > 2 else 'timeseries_group.csv'
idx = pd.date_range('2012-01-01', '2012-12-31 23:55', freq='5min')   # 105,408 steps, PST, period beginning
no_leap = idx[idx.strftime('%m-%d') != '02-29']                         # 105,120 steps


def to_2012(values_365, steps_per_day):
    """365-day series (any step) -> 5-minute 2012 series with Feb 29 = Feb 28."""
    v = np.asarray(values_365, float)
    rep = 288 // steps_per_day
    v5 = np.repeat(v, rep)                                  # hold each value over its 5-minute slots
    s = pd.Series(v5, index=no_leap)
    feb28 = s['2012-02-28'].values
    s = s.reindex(idx)
    s['2012-02-29'] = feb28
    return s


ts = pd.DataFrame(index=idx)
# wind: SAM 'Electricity to grid (kWh)' per 5-minute step -> MW = kWh x 12 / 1000
for name, f in [('Kumeyaay wind', 'kumeyaay results.csv'), ('Tule wind', 'tule results.csv')]:
    w = pd.read_csv(os.path.join(D, f)).iloc[:, 1].values
    assert len(w) == 105120, f
    ts[name] = to_2012(w * 12 / 1000, 288)
# community solar with batteries: PVWatts 'System power generated (kW)', 30-minute, 25-year lifetime -> year 1
for name, f in [('Ramona 1 PV+battery', 'Ramona 1 PVWatts 1MW Battery power gen_kw.csv'),
                ('Valley Center 1 PV+battery', 'Valley Center 1 PVWatts 1.25MW Battery power gen_kw.csv')]:
    p = pd.read_csv(os.path.join(D, f)).iloc[:17520, 1].values
    ts[name] = to_2012(p / 1000, 48)
# residential rooftop PV: workstream CSV used directly (MW, 5-minute, Pacific Standard Time)
r = pd.read_csv(os.path.join(D, 'San_Diego_Residential_PV_2028_5min.csv'))
assert len(r) == 105120
ts['Residential solar'] = to_2012(r['ResidentialPV_MW'].values, 288)
ts.index.name = 'time'
ts.round(4).to_csv(OUT)
print(ts.resample('h').mean().describe().T[['mean', 'max']].round(2))
print('GWh/yr', (ts.sum() / 12 / 1e3).round(1).to_dict())
