# San Diego Renewable Grid — Transmission, Distribution & Dispatch Model

Python model for the **ECEN 5407 Renewable Energy and Future Power Grid** project. The team models a **10%-scale San Diego electricity system** using wind, utility/community solar, residential rooftop PV, utility batteries, pumped hydro, dispatchable bioenergy and demand response.

The tool answers two different questions:

1. **Energy dispatch:** Can the proposed resources cover the hourly electrical load? How much energy is stored, discharged, or curtailed?
2. **Transmission and distribution (T&D):** Can the proposed network carry the dispatched power within modeled loading, voltage, contingency and feeder limits, and what are its estimated costs?

> **Scope:** This is an educational planning model, not a validated SDG&E operating model or a demonstration of real-time reliability. Its default dispatch uses perfect knowledge of the modeled year; the AC network study is steady-state. **Passing energy coverage does not mean transmission losses have been added to the dispatch energy requirement.**

## Quick start

Run commands from **this directory** (`TD_model_tool/`, the folder containing `run_model.py` and `make_results.py`), not from the outer GitHub repository folder.

```powershell
# Python 3.10+; use a virtual environment if desired
python -m pip install numpy pandas scipy matplotlib networkx pandapower openpyxl numba

# 1. Fast energy-balance / dispatch verification (no AC power flow)
python run_model.py --coverage

# 2. Export hourly results, curtailment metrics and report figures
python make_results.py

# 3. Complete network and cost analysis
python run_model.py
```

Outputs are written to `outputs/` and `outputs/dispatch_results/`. The model averages 5-minute inputs to **hourly** operation by default. Optional arguments are described below.

### One-command alternatives

| Command | Purpose |
|---|---|
| `python run_model.py --coverage` | Optimized dispatch and hourly energy-coverage Excel workbook; **no** AC network study |
| `python run_model.py --coverage --greedy` | Rule-based dispatch for comparison; no look-ahead |
| `python make_results.py` | Re-run optimized dispatch and generate CSVs, stacks, curtailment charts and summaries |
| `python make_results.py --start 2012-08-12 --days 7` | Select a particular week for the detailed dispatch stack |
| `python make_results.py --greedy` | Export the rule-based dispatch instead of optimized dispatch |
| `python run_model.py` | Full-year hourly AC power flow, contingency/feeder checks and cost report |
| `python run_model.py --quick` | Faster network check using every fourth modeled hour |
| `python run_model.py --skip-contingency --skip-feeder` | Full-year power flows without the contingency and feeder studies |
| `python run_model.py --keep-step` | Preserve 5-minute resolution; computationally much more expensive |

The optimizer is implemented with **SciPy HiGHS linear programming**. Check the terminal for `year-ahead schedule (linear program)` when using optimized mode; do not silently treat a fallback to greedy dispatch as an optimized run.

## Current modeled resources

The table reflects the **finished dispatch configuration**. Power capacities are not the same as annual energy generation.

| Resource | Installed/model capacity | Dispatch treatment |
|---|---:|---|
| Kumeyaay wind | 82.5 MW | Weather-derived generation profile |
| Tule wind | 82.5 MW | Weather-derived generation profile |
| Ramona 1 solar + paired battery | 1.9 MW reported output rating | Net PV/battery export in imported profile |
| Valley Center 1 solar + paired battery | 2.4 MW reported output rating | Net PV/battery export in imported profile |
| **Borrego Springs solar + paired battery** | **13 MW / 52 MWh paired battery**; net profile peaks near **21.7 MW hourly** | Imported net PV/battery export; **not** separately dispatched as a utility BESS |
| Residential rooftop PV | 50.6 MW peak modeled output | Behind-the-meter PV profile |
| **Seven utility-scale BESS sites** | **890 MW / 2,410 MWh** aggregate | Independently SOC-constrained; optimized together with other controllable resources |
| **San Vicente pumped storage** | **500 MW / 4,000 MWh** nameplate; **200 MW modeled grid connection** | Automatic pumping/generation; 80% assumed round-trip efficiency; **0 MWh minimum emergency reserve** in the current sensitivity case |
| Dispatchable bioenergy / renewable-gas engines | **19 MW** modeled | Automatically dispatched; technology, fuel supply and siting require project-specific justification |
| Demand response | 8 MW | Dispatchable reduction in demand, **not** electrical generation |

**Seven utility BESS:** Fallbrook (70 MW / 280 MWh), Escondido (30 / 120), Melrose (20 / 80), Kearny (20 / 80), Peregrine (200 / 400), Gateway (250 / 250) and Nighthawk (300 / 1,200).

**Not modeled as an eighth utility battery:** residential distributed BESS. Residential rooftop **solar** is included, but the separately developed residential battery fleet was excluded from the final dispatch case. Paired batteries at Borrego, Ramona and Valley Center are represented within their imported net-generation profiles and must **not** also be added as independently dispatched storage.

**Bioenergy capacity note:** The choice of 19 MW is benchmarked to SDG&E's reported **19 MW BioRAM procurement obligation** in its [2025 Final RPS Procurement Plan](https://www.sdge.com/sites/default/files/regulatory/2026-01/PUBLIC_%20R2401017_SDGE%20RPS%20Final%202025%20Plan.pdf). That procurement reference **does not prove** that a 19 MW renewable-gas engine is physically installed or available in the modeled San Diego island. Distinguish the modeled dispatchable resource from the actual BioRAM contract when citing it.

**San Vicente assumption note:** The 0 MWh emergency reserve and 200 MW grid connection are current model choices, not demonstrated physical operating requirements. Earlier sensitivity cases used a 2,000 MWh reserve and a 300 MW grid connection. Keep these assumptions explicit in any report.

## Project layout

```text
TD_model_tool/
├── README.md                       # This guide
├── run_model.py                    # Coverage, AC network, contingencies and cost outputs
├── make_results.py                 # Dispatch/curtailment CSV and figure generation
├── tdmodel/
│   ├── inputs.py                   # Input processing, dispatch and hourly balancing
│   ├── grid.py                     # Transmission network and AC time-series power flow
│   ├── contingency.py              # Outage checks
│   ├── feeder.py                   # Distribution/rooftop-PV feeder analysis
│   └── costs.py                    # Cost estimates
├── inputs/
│   ├── timeseries.csv              # Aligned 5-minute 2012 load and renewable profiles
│   ├── sources.csv                 # Technology, size, control, SOC and connection settings
│   ├── substations.csv             # Substation locations, load shares and transformer banks
│   ├── corridors.csv               # Modeled transmission lines/corridors
│   ├── places.csv                  # Place-name / coordinate lookup
│   └── excluded_areas.csv         # Geographic exclusion warnings
├── data_sources/                   # Raw workstream exports and input-construction aids
├── reference/                      # Supporting reference profiles
├── templates/                      # Input workbook template
└── outputs/
    ├── TD_coverage.xlsx            # Coverage-only report
    ├── TD_results.xlsx             # Full-network workbook (when full run performed)
    ├── summary.txt                 # Full-network summary (when full run performed)
    ├── network_map.png
    ├── corridor_flows.png
    └── dispatch_results/           # Hourly sharing files and report figures
```

`run_in_colab.ipynb`, if present, is an alternative/legacy entry point; the local Python workflow above is the verified process for the updated dispatch/result scripts.

## Inputs and updating the scenario

### `inputs/timeseries.csv`

- First column: `time`, then `load` in MW and named generation columns in MW. Source-column names should match the `name` entries in `sources.csv`.
- The prepared project input contains **105,408 five-minute intervals** for leap year 2012. With normal commands these become **8,784 hourly averages**.
- Automatic storage and firm generators can be absent from the time-series CSV; the dispatch engine calculates their power.
- Do **not** confuse kW, MW, and kWh per interval when importing team files.

The current **Borrego Springs Solar** column uses the new **13 MW / 52 MWh paired-battery** PVWatts export. It is a **net plant power profile**, not a command to dispatch a separate 13 MW battery. Its source CSV is in `data_sources/`.

When replacing a future PVWatts 30-minute profile, preserve the original 2012 model calendar and MW units. The existing first-year Borrego conversion selected **17,520 half-hourly samples**, converted kW to MW, expanded each value to six 5-minute samples, and inserted a February 29 equivalent to align with the 2012 leap-year input. Verify energy totals, timestamps and peak export before replacing the column. If a `fix_borrego.py` helper is included in your working copy, use or update it for this conversion; **do not run an undocumented converter blindly**.

### `inputs/sources.csv`

Each row describes a generation, storage or controllable-load resource. Particularly important fields:

| Field | Meaning |
|---|---|
| `name`, `type` | Exact resource name and model technology type |
| `mw`, `mwh` | Rated power and storage energy, respectively |
| `dispatch=auto` | Source participates in automatic storage/firm/DR scheduling |
| `efficiency` | Storage **round-trip** efficiency (not a one-way efficiency) |
| `reserve_mwh` | Storage energy unavailable to normal dispatch |
| `grid_mw` | Optional connection limit below plant nameplate |
| `connection`, `substation` | Point of interconnection and transmission/distribution treatment |
| `lat`, `lon`, `location` | Siting information |
| `grid_forming` | Reference-source designation used in the network model |
| `notes` | Explanatory notes; **update when parameters change** |

For the final scenario, confirm that San Vicente reads `mw=500`, `mwh=4000`, `efficiency=0.8`, `reserve_mwh=0` and `grid_mw=200`; dispatchable renewable-gas/biomass capacity should read `mw=19`. The Borrego row should remain in the file and its time-series column should be present.

> **Repository cleanup:** Some earlier `sources.csv` notes still refer to *18 MW engines*, *300 MW grid connection*, or a *2,000 MWh wildfire reserve*. Correct those descriptions before the final commit, even when the numeric columns already contain the new values.

The battery workstream's external-grid SAM schedules in `data_sources/batteries/` are **reference/input data**, not the optimized schedules used by the island model. The model dispatches the seven utility batteries according to the MW/MWh/efficiency values in `sources.csv`.

### Network configuration

Edit `substations.csv`, `corridors.csv`, `places.csv` and `excluded_areas.csv` to change the modeled network. The model uses a 138 kV transmission backbone, a representative 12 kV feeder study, and warnings for excluded sites (including the Miramar area). Changes to resource siting, corridor lengths or capacities can change power-flow results and costs even if hourly energy coverage remains unchanged.

## How dispatch and balancing work

The default `run_model.py --coverage` and `make_results.py` solve a **year-ahead linear program** to schedule automatic batteries, San Vicente pumped hydro, firm generation and demand response against the imported renewable profiles and load. Storage obeys energy bounds, charging/discharging power bounds, efficiency and any reserved energy. Dispatch is cyclic over the modeled year. The model then balances each hour and curtails surplus wind/solar as needed.

- **Optimized (`--coverage`, default `make_results.py`):** Perfect foresight of the 2012 load and resource time series. Use as an ideal-scheduling/reference result, **not** proof of achievable real-time performance.
- **Greedy (`--greedy`):** Charges with immediate surplus and discharges during immediate shortages, without forecast look-ahead. Intended for comparison and sensitivity tests; reliability can be worse.
- **Curtailment:** Available renewable output that is reduced to balance supply and demand. It is not battery charging or net energy consumed by storage.
- **Demand response:** Avoided load, not generated electricity.

**Power sign convention:** Positive storage MW means **discharge to the system**. Negative storage MW means **charging/pumping**. Aggregate output CSVs expose charging as a separate, positive-magnitude `*_charge_mw` column.

## Outputs and sharing data with teammates

Generate the latest files with:

```powershell
python make_results.py
```

Outputs in `outputs/dispatch_results/`:

| File | What to use it for |
|---|---|
| **`dispatch_by_source_hourly.csv`** | **Primary team handoff:** one row per hour, individual named resource dispatch schedules in MW, signed storage MW; intended to include `load_mw` as a separate column |
| `dispatch_hourly.csv` | Aggregated technology-level hourly MW (load, renewable output, gas, storage charging/discharging, SOC, curtailment, power-balance residual) |
| `dispatch_summary.csv` | Annualized load, delivered energy, storage charging/discharging, curtailment and reliability metrics |
| `dispatch_stack_week.png` / `.pdf` | Hourly dispatch stack for the hardest renewable-deficit week or a selected week |
| `dispatch_stack_year.png` / `.pdf` | **Seven-day rolling-average** annual dispatch stack; best for seasonal interpretation |
| `dispatch_stack_year_daily.png` / `.pdf` | Daily-average annual stack, with less smoothing |
| `dispatch_daily_means.csv` | Daily average MW underlying the annual view |
| `dispatch_7day_rolling_means.csv` | Smoothed annual plotting values; **not suitable for hourly balancing** |
| `curtailment_by_source_hourly.csv` | Curtailed MW for each wind or solar source, by hour |
| `curtailment_by_source_summary.csv` | Curtailment by facility, shares, peak curtailed MW and hours |
| `curtailment_monthly.csv` / `curtailment_daily.csv` | Curtailment by period and renewable technology |
| `curtailment_key_metrics.csv` | Highest-curtailment hour, day, week, month and aggregate metrics |
| `curtailment_monthly.png` / `.pdf` | Monthly wind/solar curtailment figure |
| `curtailment_daily.png` / `.pdf` | Daily curtailment figure |

### Handoff checklist for `dispatch_by_source_hourly.csv`

1. Use **hourly-average MW**, not MWh or five-minute energy.
2. There should be **8,784 rows** (leap-year 2012) before any optional annualization.
3. Use the actual `time` column to align another team's calculations.
4. Confirm the CSV includes **`load_mw`** as well as individual generation schedules. If it does not, add this in `make_results.py` immediately after `individual = X.copy()` / `individual.index.name = 'time'`:

   ```python
   individual.insert(0, 'load_mw', d['load_mw'])
   ```

   Save and rerun `python make_results.py` before sharing. This ensures the **same modeled demand** used by dispatch is included in the source-level handoff.
5. Interpret utility BESS and San Vicente values as **signed dispatch** (negative = charging); do not stack negative charging as generation.
6. This handoff is **pre-AC-network-loss** generation/dispatch; do not assume the exported power has already paid transmission losses.

The per-source file represents the **post-curtailment balanced power schedules** (`inp['X']`), not the original uncurtailed plant potential (`inp['ts']`).

### Full T&D network analysis

```powershell
python run_model.py
```

This writes/updates `outputs/TD_results.xlsx`, `outputs/summary.txt`, network figures, and the full report sheets for line and transformer loading, steady-state voltages, modeled losses, outages, the representative feeder and estimated infrastructure costs. `python run_model.py --coverage` alone **does not update the full-network workbook**.

**Important:** If only `sources.csv` or dispatch inputs have been updated, any previously committed `TD_results.xlsx` / `summary.txt` may represent an older scenario. Re-run the full model before citing those values. Report network losses separately; the model's slack source supplies AC losses in the power flow without feeding those losses back into the storage SOC dispatch.

## Baseline results — optimized dispatch

These values are from the finalized **19 MW firm-generation, 200 MW San Vicente connection, 0 MWh hydro reserve** hourly coverage case with the updated Borrego 13 MW / 52 MWh paired-battery profile. Regenerate after every input change.

| Metric | Latest optimized coverage result |
|---|---:|
| Annualized load | **407.5 GWh** |
| Peak load | **112.2 MW** |
| Unserved energy | **0.0 MWh** |
| Hours with unmet load | **0** |
| Renewable energy curtailed | **262.0 GWh** |
| Renewable-gas/dispatchable generation | **8.4 GWh** |
| Available renewable energy curtailed | **~39.0%** |
| Worst curtailment month | **March (~44.6 GWh)** |
| Maximum modeled hour of curtailment | **~190 MW**, March 8 at noon |

The large amount of curtailment coexists with late-summer renewable shortages because the **timing** of wind/solar output differs from the timing of demand. Zero unmet load here relies on idealized year-ahead dispatch and **does not include an iterative adjustment for AC line and transformer losses**.

**Energy accounting:** The 2012 input includes 8,784 hours. Many annual summary values are normalized to an **8,760-hour equivalent** for comparison; the raw hourly/daily/monthly CSVs retain the complete leap-year chronology. Do not combine an annualized GWh number with a 2012 raw total without checking the factor.

## Interpretation and limitations

- Network model is a **steady-state AC** simulation; it does not simulate sub-second voltage/frequency control, short-circuit protection, or inverter dynamics.
- Optimized annual dispatch has **perfect foresight**; real operating reliability requires forecast errors and control constraints to be studied separately.
- The detailed dispatch schedules **do not automatically net out AC losses**, even when a separate AC power flow calculates those losses.
- The feeder is a **representative test feeder**, not a detailed measured model of actual SDG&E residential circuits.
- The procurement figure supporting a 19 MW bioenergy benchmark is not evidence of a local 19 MW renewable-gas facility.
- The 0 MWh San Vicente minimum reserve is a **scenario assumption**; it does not demonstrate resilience during a wildfire shutoff or other emergency.
- The result files are derived artifacts: regenerate them when source capacities, input profiles, dispatch rules, or model code change.

## Reproducing and committing an update

1. Modify `inputs/` (and any input-conversion script) in the local working copy.
2. Run `python run_model.py --coverage` and confirm the expected dispatch method and reliability.
3. Run `python make_results.py` to refresh **source-level load/dispatch CSVs and figures**.
4. Run `python run_model.py` to refresh AC network reports if a full-network result will be shared or cited.
5. Inspect `git status`, exclude `.venv/`, `__pycache__/`, backups and superseded exports, and commit only the files you intend to publish.
6. Push to your `td-model-final` branch or open a pull request after teammates review the outputs.

The root repository also contains other project workstreams. **This README applies specifically to the `TD_model_tool/` subdirectory.**
