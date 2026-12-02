
# San Diego Residential BESS — Python Model

## 1. Overview

This Python model simulates residential battery energy storage systems (BESS) for a hypothetical utility representing 10% of San Diego's electricity demand.

The model calculates residential battery adoption and simulates charging and discharging at five-minute intervals.

The model is intended to integrate with the team's larger renewable energy grid simulation. Residential PV generation, utility-scale generation, and electrical demand are calculated separately.

**Important:** This BESS model does not calculate solar generation. It receives either a net grid load or a battery dispatch command from the main grid model.

## 2. Project Files

| File | Description |
|---|---|
| `settings.json` | Battery parameters, housing stock, adoption rates, and dispatch settings |
| `BESS_calc.py` | Battery physics, SOC updates, energy balance, temperature, and operating limits |
| `residential_bess.py` | Residential adoption calculations and fleet-level battery simulation |
| `run_residential_bess.py` | Optional standalone simulation using CSV inputs |
| `test_bess.py` | Verification tests for the battery model |
| `test_grid_connection.py` | Example integration with a simulated electricity grid |
| `check_setup.py` | Checks the model configuration |
| `README_BESS_res.md` | Model documentation and integration instructions |

No additional Python packages are required.

## 3. Baseline Battery Fleet

The model calculates battery installations based on residential PV adoption from 2022 through 2028.

The default scenario produces the following 2028 battery fleet:

| Parameter | Value |
|---|---:|
| Residential PV installations | 10,787 |
| Residential BESS installations | 4,817 |
| Total rated battery power | 30.611 MW |
| Total nominal battery energy | 68.875 MWh |
| Round-trip efficiency | 85% |
| Minimum SOC | 10% |
| Maximum SOC | 90% |
| Initial SOC | 50% |
| Simulation timestep | 5 minutes |

The battery fleet is grouped into five residential housing categories:

- Detached housing
- Attached housing
- Multifamily housing (2–4 units)
- Multifamily housing (5–19 units)
- Multifamily housing (20+ units)

Each category contains representative battery installations with shared operating characteristics.

The fleet operates as an aggregated residential storage resource, rather than as thousands of individually controlled batteries.

## 4. Integrating the BESS With the Grid Model

The recommended approach is to import the `ResidentialBESS` class into the team's main grid simulation.

The grid model should calculate its electricity demand and renewable generation before calling the battery model.

### Step 1: Import the battery model

```python
from residential_bess import ResidentialBESS
```

The Python interpreter must be able to locate `residential_bess.py` and `BESS_calc.py`.

If the grid simulation is located in another folder, adjust the Python import path accordingly.

### Step 2: Initialize the battery fleet

```python
bess = ResidentialBESS("settings.json")
```

This loads the housing stock, battery capacities, adoption rates, and operating parameters.

**Only initialize the battery fleet once before the simulation loop.**

Reinitializing the model during the simulation will reset battery SOC and stored energy.

### Step 3: Calculate grid net load

The grid model should calculate:

```python
net_load_MW = total_load_MW - total_generation_MW
```

Where:

- Positive net load indicates an electricity deficit.
- Negative net load indicates excess renewable generation.
- Zero net load indicates balanced generation and demand.

Residential PV generation should already be included in `total_generation_MW`.

### Step 4: Run battery dispatch

The battery model can be called once per five-minute interval:

```python
from residential_bess import ResidentialBESS

# Initialize once
bess = ResidentialBESS("settings.json")

# Run for every five-minute interval
for time, net_load in zip(timestamps, net_load_5min):

    result = bess.step(
        net_load_MW=net_load,
        dt_hours=5/60,
        ambient_C=25.0,
        timestamp=str(time)
    )

    # Actual battery power
    battery_power_MW = result["P_actual_MW"]

    # Grid imbalance after battery dispatch
    remaining_load_MW = result["P_remaining_MW"]

    # Battery state of charge
    battery_soc = result["SOC"]

# Optional: export results after simulation
bess.export_csvs("outputs")
```

The battery model automatically determines whether to charge or discharge based on net load.

Battery operation is constrained by rated power, available stored energy, SOC limits, and temperature-dependent limitations.

## 5. Battery Power Sign Convention

All fleet power values are in MW.

| Battery Power | Meaning |
|---|---|
| Positive | Battery discharging to the grid |
| Negative | Battery charging from the grid |
| Zero | Battery idle |

For example:

```python
net_load_MW = 10.0

result = bess.step(net_load_MW=net_load_MW)

remaining_load_MW = result["P_remaining_MW"]
```

If the battery delivers 5 MW, the remaining grid deficit is 5 MW.

The governing relationship is:

```python
P_remaining_MW = net_load_MW - P_actual_MW
```

## 6. Automatic Charging and Discharging

The model includes a configurable automatic dispatch strategy.

Default settings:

| Parameter | Value |
|---|---:|
| Charging power fraction | 0.15 |
| Discharging power fraction | 0.50 |
| Minimum surplus for charging | 0 MW |
| Minimum deficit for discharging | 0 MW |

These parameters are located under the `simulation` section of `settings.json`.

The charging and discharging fractions represent percentages of **total rated fleet power**, not battery SOC.

For the current 30.611 MW battery fleet:

- Maximum automatic charging request: approximately 4.592 MW.
- Maximum automatic discharging request: approximately 15.306 MW.

Actual battery power may be lower depending on available grid surplus or deficit, SOC, and battery operating limitations.

These parameters can also be overridden during a simulation:

```python
result = bess.step(
    net_load_MW=-10.0,
    charge_power_fraction=0.25,
    discharge_power_fraction=0.75
)
```

This example permits charging requests up to 25% and discharging requests up to 75% of installed rated power.

## 7. External Battery Dispatch

Alternatively, the grid team may directly specify a requested battery power.

This allows a central dispatch controller to coordinate residential battery operation with other energy storage resources.

```python
result = bess.step(
    power_command_MW=-4.0,
    dt_hours=5/60,
    ambient_C=25.0
)
```

A command of `-4.0 MW` requests battery charging.

A command of `+4.0 MW` requests battery discharging.

External commands override the automatic charging/discharging fractions but do not override physical battery limitations.

If the grid model also needs the remaining net load, both values can be supplied:

```python
result = bess.step(
    net_load_MW=-10.0,
    power_command_MW=-4.0
)

remaining_load_MW = result["P_remaining_MW"]
```

In this case, the battery follows the specified power command while the model calculates its impact on the grid.

## 8. Important Simulation Outputs

Each call to `bess.step()` returns a dictionary containing the following values:

| Output | Description |
|---|---|
| `P_requested_MW` | Battery power requested by the dispatch controller |
| `P_actual_MW` | Actual battery power after physical constraints |
| `P_unfulfilled_MW` | Difference between requested and actual battery power |
| `P_remaining_MW` | Remaining grid imbalance after battery dispatch |
| `SOC` | Fleet energy-weighted average state of charge |
| `E_stored_MWh` | Total energy currently stored in the batteries |
| `T_mean_C` | Fleet energy-weighted average battery temperature |
| `AC_conversion_loss_MWh` | Battery conversion losses for the interval |
| `by_housing_type` | Individual housing-category battery results |

For example:

```python
result = bess.step(net_load_MW=10.0)

print("Battery Power:", result["P_actual_MW"], "MW")
print("Battery SOC:", result["SOC"] * 100, "%")
print("Stored Energy:", result["E_stored_MWh"], "MWh")
print("Remaining Load:", result["P_remaining_MW"], "MW")
```

Battery SOC is expressed as a decimal between 0 and 1.

## 9. Battery State Persistence

The model preserves battery state between consecutive simulation intervals.

Stored energy, SOC, and temperature are updated after every call to `bess.step()`.

This allows the battery model to accurately represent charging and discharging over an entire simulation period.

**Do not create a new `ResidentialBESS` object during each timestep.**

To intentionally restart the simulation:

```python
bess.reset()
```

This restores the initial SOC and clears the previous dispatch history.

## 10. Running the Model Independently

The battery model can be tested without the team's full grid simulation.

Open `settings.json` and modify:

```json
"mode": "stock_only"
```

Available modes:

### stock_only

Calculates installed battery counts and capacities.

No external grid data is required.

### net_load_following

Requires a CSV containing:

```csv
Datetime,NetLoad_MW
2028-01-01T00:00:00,-10.0
2028-01-01T00:05:00,-8.0
2028-01-01T00:10:00,5.0
```

### external_command

Requires a CSV containing:

```csv
Datetime,BESS_Command_MW
2028-01-01T00:00:00,-4.0
2028-01-01T00:05:00,-4.0
2028-01-01T00:10:00,5.0
```

An optional `Ambient_C` column may be included.

CSV timestamps must be consecutive and separated by the configured simulation timestep.

The CSV file path is controlled by `simulation.input_csv` in `settings.json`.

Run:

```bash
python run_residential_bess.py
```

The `simulation.mode` setting controls the standalone runner. It does not prevent the grid team from directly calling `bess.step()`.

## 11. Exported Results

The model can export results to the `outputs/` folder.

Generated files include:

- `residential_bess_stock.csv` — Battery installations and capacities by housing type.
- `residential_bess_adoption.csv` — Annual PV and BESS adoption results.
- `residential_bess_dispatch.csv` — Time-dependent battery power, SOC, energy, temperature, and losses.
- `summary.json` — Overall simulation summary from the standalone runner.

The dispatch CSV is generated after running the simulation and is not required as an input to the main grid model.

## 12. Model Verification

The model includes built-in verification tests.

Run:

```bash
python test_bess.py
```

Expected result:

```text
Ran 11 tests in ...

OK
```

These tests verify:

- Housing-based battery adoption
- Battery charging and discharging
- Battery power limits
- SOC constraints
- Charge/discharge efficiency
- Temperature behavior
- Automatic dispatch fractions
- Grid surplus and deficit response
- State persistence
- Reset behavior
- Energy conservation

The grid integration example can be tested using:

```bash
python test_grid_connection.py
```

This runs a short sequence of charging and discharging commands and demonstrates that battery SOC persists between timesteps.

## 13. Model Assumptions and Limitations

The following assumptions should be considered when using the battery model:

1. Residential batteries are assumed to be paired with newly installed PV systems.
2. Adoption rates are scenario assumptions rather than predictions of actual installations.
3. The battery fleet is aggregated into five residential housing categories.
4. All batteries within a category share SOC and temperature.
5. Charging and discharging are limited by available stored energy and rated power.
6. Battery efficiency is modeled using an assumed 85% round-trip efficiency.
7. Thermal behavior and derating curves are preliminary engineering approximations.
8. Battery calendar aging, permanent capacity degradation, and standby losses are not currently modeled.
9. The model does not independently calculate residential solar generation.
10. Individual feeder constraints and distribution-network electrical limitations are not represented.
11. Dispatch optimization and financial calculations are not currently included.

The model is intended to provide a physically constrained, aggregate residential battery resource for the team's renewable grid simulation.

## 14. References

- City of San Diego, *FY 2025–2029 Consolidated Plan*. Residential housing inventory.
- Lawrence Berkeley National Laboratory, *U.S. Distributed Solar and Storage: 2026 Data Update*. Distributed storage adoption context.
- NREL/NLR, *2025 Annual Technology Baseline — Residential Battery Storage*. Technology and cost benchmarks.
- DiOrio et al., *Technoeconomic Modeling of Battery Energy Storage in SAM*. Battery modeling methodology.
- System Advisor Model (SAM), Battery Storage Documentation. Battery performance and lifetime modeling.

Project-specific battery ratings, thermal assumptions, adoption probabilities, and operating parameters are documented in `settings.json`.
