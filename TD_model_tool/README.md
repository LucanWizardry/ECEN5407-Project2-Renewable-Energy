# T&D model: self-serve tool

Checks whether the group's generation design works on the wires. You give it each source's output and the
load, and it runs a full year of AC power flows on the 138 kV island network, outage checks, a rooftop-solar
feeder check and a cost estimate. Everything comes back in one Excel workbook.

What's in `inputs/` now (the group's design, December 2):

| Source | Data | Size | Connects at |
|---|---|---|---|
| Kumeyaay wind, Tule wind | Wind workstream (SAM, 5-minute, 2012 weather) | 82.5 MW each | Boulevard (138 kV) |
| Ramona 1, Valley Center 1 PV + battery | Solar workstream (PVWatts with 1 MW / 1.25 MW battery, 30-minute) | 1.9 and 2.4 MW | 12 kV feeders |
| Residential solar | Residential workstream CSV, used as is (5-minute, 105.5 GWh a year) | 50.6 MW peak output | Behind the meter |
| San Vicente pumped storage | Storage workstream nameplate: 500 MW for 8 hours, at 32.9148, -116.933; dispatched by the tool (80 % round trip assumed). Grid-forming reference | 500 MW / 4,000 MWh | New San Vicente substation, 19-mile line to Mission |
| Utility batteries (7) | Battery workstream sheet: Fallbrook 70 MW / 280 MWh, Escondido 30/120, Melrose (Vista) 20/80, Kearny 20/80, Peregrine 200/400 (via Silvergate substation), Gateway 250/250, Nighthawk (Poway) 300/1,200. Round-trip efficiency 89-90 % from their SAM files; dispatched by the tool together with San Vicente | 890 MW / 2,410 MWh | North County chain Fallbrook-Vista-Escondido-Poway-San Vicente; Silvergate-Mission; Otay Mesa-East County; Kearny at Mission |
| Renewable-gas engines | **Placeholder** from the sizing model; dispatched by the tool | 18 MW | Mission |
| Demand response | **Placeholder** from the sizing model; dispatched by the tool | 8 MW | Behind the meter |

The battery workstream's SAM dispatch files (`data_sources/batteries/`) are not used as fixed schedules: they were run against an outside grid and would charge up to 1,185 MW at once (537 GWh a year, more than the island's whole load). The tool schedules the batteries from their MW, MWh and efficiency instead; the files set the efficiencies.

`data_sources/` holds every original workstream file and the scripts that turn them into `inputs/timeseries.csv`.
**Check with the wind team:** the SAM wind files are read as kWh per 5-minute step (82.5 MW per farm). If they
are kW, each farm is 6.9 MW and the design changes completely.

**Miramar is off limits.** Mission is the only load center. `excluded_areas.csv` makes the tool warn if any source
or substation lands inside the base.

## Run it

**Option A: Google Colab (nothing to install)**
1. Open https://colab.research.google.com and upload `run_in_colab.ipynb` (File > Upload notebook).
2. Run the cells in order. The notebook asks you to upload this zip, and optionally your own input files.
3. It downloads `outputs.zip` when it's done.

**Option B: your own computer (Python 3.10 or newer)**
```
pip install pandapower openpyxl matplotlib numba
python run_model.py            # full year, about 8 minutes
python run_model.py --quick    # every 4th hour, about 4 minutes, for checking inputs
python run_model.py --coverage # seconds: does supply cover the load in every step? (run this first)
```

## What to put in `inputs/`

You only need two files. The rest are optional edits. You can use CSV files, or one Excel workbook named
`TD_inputs.xlsx` with the same sheet names (see `templates/TD_inputs_template.xlsx`).

**1. `timeseries.csv`**: first column `time` (Pacific Standard Time), then a column named `load` (system load,
MW) and one column per source (MW). Any time step works; 5-minute data are averaged to hourly unless you
add `--keep-step`. Storage is positive when discharging and negative when charging (pumping).

**2. `sources.csv`**: one row per source column.

| Column | What to enter |
|---|---|
| `name` | Same as the column name in `timeseries.csv` |
| `type` | solar, wind, hydro, pumped storage, battery, engine (or geothermal, biomass...), demand response, residential solar, home battery, load |
| `mw` | Size in MW (if blank, the tool uses the largest value in the time series) |
| `mwh` | Storage only (if blank, 4 hours is assumed) |
| `location` | A place name such as `Jacumba` or `San Vicente Reservoir` (see `places.csv`), **or** fill `lat` and `lon` |
| `connection` | `transmission` (default), `distribution` (12 kV, e.g. community solar) or `behind_meter` (rooftop, home batteries) |
| `substation` | Optional: name of a substation in `substations.csv` to connect to |
| `grid_forming` | Optional: `yes` for the storage plant that holds voltage and frequency (otherwise the largest storage at a load center) |
| `dispatch` | Optional: `auto` for storage, firm plants (engine, hydro) or demand response with no time series. The tool schedules them for the whole year at once (a linear program with perfect foresight, like running a reservoir with forecasts): it keeps storage for the hours that need it, then uses firm plants, then demand response, to avoid unserved energy. It also reports how much extra firm capacity would be needed to serve every hour. `--greedy` uses a simple rule instead (charge any surplus, discharge into any shortfall) to show what happens without forecasts |
| `efficiency` | Optional, storage with `dispatch = auto`: round-trip efficiency (default 0.9) |
| `reserve_mwh` | Optional, storage with `dispatch = auto`: energy always kept back for emergencies such as a wildfire shutoff |
| `grid_mw` | Optional: connection limit in MW when it is smaller than the nameplate (e.g. San Vicente: 500 MW plant connected at 300 MW) |

**Optional edits**
- `substations.csv`: add a row to model another substation (name, lat, lon). Load centers carry the load
  (`load_share`) and the 138/12 kV transformer banks. `reactor_mvar` adds a shunt reactor.
- `corridors.csv`: 138 kV lines between substations (miles, circuits). Set `existing` to `yes` to leave it out of the cost. `via_lat`/`via_lon` (optional) only bend the line on the map.
- `places.csv`: place names and coordinates used to locate sources.
- `excluded_areas.csv`: areas the project may not use (name, lat, lon, radius in miles). The tool warns if a source or substation falls inside one.

**How sources are placed.** A source within 5 miles of a substation connects there. A source farther away gets
its own new substation and a 138 kV double-circuit line to the nearest substation (straight-line distance × 1.2).
Rooftop solar, home batteries and demand response are spread over the load centers by load share and also go
into the feeder check.

**Unbalanced inputs.** Files from different workstreams rarely add up exactly. The tool balances every hour. In a
surplus it curtails wind and solar, then turns down dispatchable plants and storage discharge. In a shortfall it
reduces storage charging, then reports the rest as unserved energy. Everything it changes is listed in the
`energy_balance` sheet.

## What you get (`outputs/`)

| File / sheet | Contents |
|---|---|
| `summary.txt`, sheet `summary` | Key numbers with PASS / CHECK against the limits |
| `input_warnings`, `input_check` | What the tool assumed or changed for each source, and where it connected |
| `energy_balance` | Hourly load, supply, curtailment, unserved energy, battery state of charge |
| `TD_coverage.xlsx` (from `--coverage`) | Load coverage by hour, month and source, before any network work |
| `corridors`, `hourly` | Line flows and loadings, losses, voltages |
| `P1_single_outages`, `P7_corridor_loss` | Outage results (lose one circuit or bank; lose a whole corridor) |
| `feeder`, `feeder_hosting_sweep` | Rooftop solar vs. the feeder hosting limit. With 5-minute data, it also checks the voltage change over 5 minutes on the cloudiest-swing days, and the change if all rooftop PV trips at once (limit 3 %) |
| `costs`, `cost_detail` | Capital and yearly O&M of lines, substations and banks; $/MWh |
| `network_map.png`, `corridor_flows.png` | Figures for the report and slides |

**Using the results.** Add the losses to the load in the energy balance. Add the transmission $/MWh to the
system cost. Keep rooftop solar below the feeder hosting limit. Re-site or re-size any source that causes a CHECK.

## Main assumptions
- Mission is the only load center (Miramar is off limits). All load is served there through six 28 MVA 138/12 kV banks. Both wind farms connect at Boulevard, 60 miles east, over one double-circuit line; San Vicente pumped storage connects over a 19-mile double circuit to Mission and a 14-mile single circuit to East County. Four North County batteries tie into San Vicente through a Fallbrook-Vista-Escondido-Poway chain; Peregrine connects through Silvergate, Gateway through Otay Mesa to East County, and Kearny at Mission.
- 138 kV lines are 795 kcmil ACSR "Drake", rated 217 MVA per circuit. The 138/12 kV banks have tap changers.
- Limits: 0.95 to 1.05 pu voltage and 100 % loading in normal operation; 0.90 to 1.10 pu after an outage.
- The feeder is the IEEE 33-bus test feeder, not a real SDG&E feeder. The voltage limit is 1.05 pu (ANSI C84.1 Range A).
- Costs use MISO unit costs ($2.9M per mile of double circuit). The high case is 2× for California. O&M is $14,481 per circuit-mile per year for lines and 3% of capital per year for substations and banks.
- The model is steady state only: no frequency dynamics, fault current or protection studies.
