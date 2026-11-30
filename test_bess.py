
"""Run all battery-model verification tests with Python's unittest library.

Run this file directly in VS Code. No additional packages are required.
Verifies adoption, SOC/power constraints, state persistence, surplus/deficit
logic, externally specified dispatch, temperature behavior and conservation.
"""

import json
import unittest
from pathlib import Path

from BESS_calc import (
    BatteryParameters, battery_step, initialize_battery,
)
from residential_bess import ResidentialBESS, initialize_fleet


SETTINGS = json.loads((Path(__file__).resolve().parent / "settings.json").read_text())


class BESSModelTests(unittest.TestCase):
    def test_adoption_reproduces_matlab(self):
        stock, adoption = initialize_fleet(SETTINGS)
        self.assertEqual(sum(r["PVSystems2028"] for r in stock), 10787)
        self.assertEqual(sum(r["BESSSystems2028"] for r in stock), 4817)
        self.assertAlmostEqual(sum(r["InstalledEnergy_MWh"] for r in stock), 68.87475)
        self.assertAlmostEqual(sum(r["InstalledPower_MW"] for r in stock), 30.611)
        self.assertEqual(len(adoption), 35)

    def test_baseline_battery_energy_and_power(self):
        params = BatteryParameters(13.5, 6.0, temperature_model_enabled=False)
        state = initialize_battery(params, 0.5)
        cmds = [-6.0] * 24 + [0.0] * 12 + [6.0] * 36
        results = [battery_step(params, state, p, 5 / 60) for p in cmds]
        e_charge_ac = -sum(min(0, r["P_actual_kW"]) for r in results) * 5 / 60
        e_discharge_ac = sum(max(0, r["P_actual_kW"]) for r in results) * 5 / 60
        losses = sum(r["conversion_loss_kWh"] for r in results)
        self.assertAlmostEqual(e_charge_ac, 5.857, places=3)
        self.assertAlmostEqual(e_discharge_ac, 9.957, places=3)
        self.assertAlmostEqual(losses, 1.300, places=3)
        self.assertAlmostEqual(results[-1]["SOC"], 0.10, places=8)

    def test_charge_fraction_and_surplus(self):
        bess = ResidentialBESS(SETTINGS)
        result = bess.step(net_load_MW=-10.0)
        self.assertAlmostEqual(result["P_requested_MW"], -0.15 * 30.611)
        self.assertAlmostEqual(result["P_actual_MW"], -0.15 * 30.611)
        self.assertAlmostEqual(result["P_remaining_MW"], -10 + 0.15 * 30.611)

    def test_charge_limited_by_surplus(self):
        bess = ResidentialBESS(SETTINGS)
        result = bess.step(net_load_MW=-2)
        self.assertAlmostEqual(result["P_actual_MW"], -2.0)

    def test_discharge_limited_by_deficit(self):
        bess = ResidentialBESS(SETTINGS)
        result = bess.step(net_load_MW=10)
        self.assertAlmostEqual(result["P_actual_MW"], 10)

    def test_state_persists_between_steps(self):
        bess = ResidentialBESS(SETTINGS)
        r1 = bess.step(net_load_MW=-10)
        r2 = bess.step(net_load_MW=-10)
        self.assertGreater(r2["E_stored_MWh"], r1["E_stored_MWh"])
        self.assertEqual(len(bess.history), 2)

    def test_full_or_empty_no_dispatch(self):
        bess = ResidentialBESS(SETTINGS)
        bess.reset(soc_initial=0.90)
        self.assertAlmostEqual(bess.step(net_load_MW=-10)["P_actual_MW"], 0.0)
        bess.reset(soc_initial=0.10)
        self.assertAlmostEqual(bess.step(net_load_MW=10)["P_actual_MW"], 0.0)

    def test_external_command_is_physically_limited(self):
        bess = ResidentialBESS(SETTINGS)
        result = bess.step(power_command_MW=999.0)
        self.assertLessEqual(result["P_actual_MW"], bess.rated_power_MW + 1e-9)
        self.assertGreater(result["P_unfulfilled_MW"], 0)

    def test_command_override_and_reset(self):
        bess = ResidentialBESS(SETTINGS)
        result = bess.step(net_load_MW=-10, power_command_MW=3)
        self.assertAlmostEqual(result["P_actual_MW"], 3)
        self.assertAlmostEqual(result["P_remaining_MW"], -13)
        bess.reset()
        self.assertAlmostEqual(bess.soc, 0.5)
        self.assertEqual(len(bess.history), 0)

    def test_cold_charge_derating(self):
        params = BatteryParameters(13.5, 6.0)
        state = initialize_battery(params, soc_initial=0.5, ambient_C=0)
        response = battery_step(params, state, -6, 5 / 60, ambient_C=0)
        self.assertAlmostEqual(response["P_actual_kW"], 0)

    def test_fleet_energy_balance(self):
        bess = ResidentialBESS(SETTINGS)
        e0 = bess.stored_energy_MWh
        rows = [bess.step(net_load_MW=x) for x in [-15, -15, 12, 12, -10]]
        dt = 5/60
        charge = sum(-min(0, r["P_actual_MW"]) * dt for r in rows)
        discharge = sum(max(0, r["P_actual_MW"]) * dt for r in rows)
        losses = sum(r["AC_conversion_loss_MWh"] for r in rows)
        self.assertAlmostEqual(bess.stored_energy_MWh - e0,
                               charge - discharge - losses, places=7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
