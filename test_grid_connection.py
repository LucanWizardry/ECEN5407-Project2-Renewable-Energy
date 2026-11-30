
"""
test_grid_connection.py

San Diego Residential BESS
Grid Integration Demonstration

Purpose
-------
Demonstrate how the distribution model can call
the residential battery fleet during consecutive
five-minute simulation intervals.

The example uses hypothetical net-load values.

Sign conventions
----------------
Net load > 0: grid electricity deficit
Net load < 0: excess renewable generation

Battery power > 0: discharging
Battery power < 0: charging

This script does not require solar generation CSVs.
"""

from residential_bess import ResidentialBESS

# -----------------------------------------------
# 1. Initialize battery fleet once
# -----------------------------------------------

bess = ResidentialBESS("settings.json")

print("\nRESIDENTIAL BESS GRID TEST")
print("---------------------------")

print(f"Fleet power: {bess.rated_power_MW:.3f} MW")
print(f"Fleet energy: {bess.nominal_energy_MWh:.3f} MWh")
print(f"Initial SOC: {bess.soc:.2%}")

# -----------------------------------------------
# 2. Example five-minute grid conditions
# -----------------------------------------------

# Negative values represent renewable surplus.
# Positive values represent electricity deficits.

net_load_MW = [
    -10.0,
    -8.0,
    -5.0,
    0.0,
    5.0,
    10.0,
    12.0,
    -6.0
]

dt_hours = 5 / 60

# -----------------------------------------------
# 3. Run consecutive timesteps
# -----------------------------------------------

print("\nStep | Net Load | BESS Power | SOC | Remaining Load")

for step_number, net_load in enumerate(net_load_MW, 1):

    result = bess.step(
        net_load_MW=net_load,
        dt_hours=dt_hours,
        ambient_C=25.0
    )

    print(
        f"{step_number:4d} | "
        f"{net_load:+8.2f} MW | "
        f"{result['P_actual_MW']:+8.3f} MW | "
        f"{result['SOC']:6.2%} | "
        f"{result['P_remaining_MW']:+8.3f} MW"
    )

# -----------------------------------------------
# 4. Final summary
# -----------------------------------------------

print("\nFINAL BATTERY STATE")
print("---------------------------")

print(f"Final SOC: {bess.soc:.2%}")

print(
    f"Stored energy: "
    f"{bess.stored_energy_MWh:.3f} MWh"
)

print(f"Simulated intervals: {len(bess.history)}")

# -----------------------------------------------
# 5. Export optional simulation history
# -----------------------------------------------

bess.export_csvs("outputs/grid_test")

print("\nGrid connection test complete.")
