
"""Residential battery adoption and stateful fleet interface for San Diego.

Import `ResidentialBESS` in the distribution model. Initialize it ONCE,
then call `.step(...)` for each 5-minute interval. No PV generation
model or generation CSV is read here; net load is supplied by the grid team.

The fleet is represented by five homogeneous housing-category cohorts.
Within a category all installations use the same SOC and temperature.
This is suitable for aggregate balancing, not yet independent nodal dispatch.

Battery adoption is linked to NEW PV installations to preserve the source
MATLAB adoption assumptions; this module NEVER calculates PV generation.
All fleet power is MW (positive = discharge; negative = charge).
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any, Mapping

from BESS_calc import (
    BatteryParameters,
    available_power_kW,
    battery_step,
    initialize_battery,
)


def matlab_round_nonnegative(value: float) -> int:
    """Replicate MATLAB round(x) for nonnegative installation counts."""
    if not (math.isfinite(value) and value >= 0):
        raise ValueError("Expected a finite nonnegative value")
    return math.floor(value + 0.5)


def initialize_fleet(settings: Mapping[str, Any]) -> tuple[list[dict], list[dict]]:
    """Return (2028_stock, annual_adoption) from configured housing stock.

    Uses the same *iterative, annually rounded* PV-installation formula
    as init_residential_stock.m, followed by battery attachment to NEW PV.
    No historical PV generation data or irradiance is required.
    """
    housing = settings["housing"]
    adoption = settings["adoption"]
    cats = housing["categories"]
    scale = float(housing["utility_scale"])
    if not 0 < scale <= 1 or not cats:
        raise ValueError("Invalid utility_scale or empty housing categories")

    start_year = int(adoption["start_year"])
    end_year = int(adoption["end_year"])
    if end_year < start_year:
        raise ValueError("end_year must not precede start_year")
    attachment = adoption["battery_attachment_by_year"]
    for year in range(start_year, end_year + 1):
        if str(year) not in attachment:
            raise ValueError(f"Missing battery attachment for {year}")
        rate = float(attachment[str(year)])
        if not (0 <= rate <= 1):
            raise ValueError(f"Invalid attachment rate for {year}")

    records = []
    for cat in cats:
        units = matlab_round_nonnegative(float(cat["city_units"]) * scale)
        units_per_bldg = float(cat["units_per_building"])
        if not units_per_bldg > 0:
            raise ValueError("units_per_building must be positive")
        buildings = matlab_round_nonnegative(units / units_per_bldg)
        weight = float(cat["pv_adoption_weight"])
        if weight < 0:
            raise ValueError("pv_adoption_weight cannot be negative")
        if float(cat["battery_kWh"]) <= 0 or float(cat["battery_kW"]) <= 0:
            raise ValueError("battery energy/power ratings must be positive")
        records.append({
            "HousingType": str(cat["type"]),
            "HousingUnits": units,
            "Buildings": buildings,
            "Weight": weight,
            "BatteryEnergy_kWh": float(cat["battery_kWh"]),
            "BatteryPower_kW": float(cat["battery_kW"]),
            "N_PV": 0,
            "N_BESS": 0,
        })

    first_target = matlab_round_nonnegative(
        float(adoption["reference_city_housing_units"])
        * scale * float(adoption["first_year_pv_target_fraction"])
    )
    denominator = sum(row["Buildings"] * row["Weight"] for row in records)
    if denominator <= 0:
        raise ValueError("PV adoption weights yield zero eligible buildings")
    base_rate = first_target / denominator
    for row in records:
        row["AnnualAdoptionRate"] = base_rate * row["Weight"]
        if row["AnnualAdoptionRate"] > 1:
            raise ValueError("PV adoption rate exceeds 100% for a housing type")

    annual_adoption = []
    for year in range(start_year, end_year + 1):
        attach_rate = float(attachment[str(year)])
        for row in records:
            remaining = row["Buildings"] - row["N_PV"]
            new_pv = min(
                remaining,
                matlab_round_nonnegative(remaining * row["AnnualAdoptionRate"]),
            )
            new_bess = min(new_pv, matlab_round_nonnegative(new_pv * attach_rate))
            row["N_PV"] += new_pv
            row["N_BESS"] += new_bess
            annual_adoption.append({
                "Year": year,
                "HousingType": row["HousingType"],
                "NewPVSystems": new_pv,
                "NewBESSSystems": new_bess,
                "BatteryAttachmentRate": attach_rate,
                "CumulativePVSystems": row["N_PV"],
                "CumulativeBESSSystems": row["N_BESS"],
            })

    soc_min = float(settings["battery"]["soc_min"])
    soc_max = float(settings["battery"]["soc_max"])
    stock = []
    for row in records:
        count = row["N_BESS"]
        energy_mwh = count * row["BatteryEnergy_kWh"] / 1000
        power_mw = count * row["BatteryPower_kW"] / 1000
        stock.append({
            "HousingType": row["HousingType"],
            "HousingUnits": row["HousingUnits"],
            "Buildings": row["Buildings"],
            "AnnualPVAdoptionRate": row["AnnualAdoptionRate"],
            "PVSystems2028": row["N_PV"],
            "BESSSystems2028": count,
            "BatteryEnergy_kWh": row["BatteryEnergy_kWh"],
            "BatteryPower_kW": row["BatteryPower_kW"],
            "InstalledEnergy_MWh": energy_mwh,
            "InstalledPower_MW": power_mw,
            "UsableEnergy_MWh": energy_mwh * (soc_max - soc_min),
        })

    return stock, annual_adoption


class ResidentialBESS:
    """Stateful fleet component for use inside the distribution-model loop.

    The caller controls grid generation/load calculations and may either:
      * pass `net_load_MW` to request automatic surplus/deficit following; or
      * pass `power_command_MW` for direct signed AC power dispatch.

    Supplying both is allowed: `power_command_MW` controls dispatch while
    `net_load_MW` is used only to compute the residual grid imbalance.

    Call once per timestep; never reinstantiate during a simulation year.
    `reset()` intentionally restarts SOC and clears logging between runs.
    """

    def __init__(self, settings: str | Path | Mapping[str, Any] = "settings.json"):
        if isinstance(settings, Mapping):
            self.settings = dict(settings)
        else:
            file = Path(settings)
            if not file.is_absolute():
                file = Path(__file__).resolve().parent / file
            with file.open("r", encoding="utf-8") as f:
                self.settings = json.load(f)

        self.stock, self.adoption = initialize_fleet(self.settings)
        self.rated_power_MW = sum(row["InstalledPower_MW"] for row in self.stock)
        self.nominal_energy_MWh = sum(row["InstalledEnergy_MWh"] for row in self.stock)
        if self.nominal_energy_MWh <= 0:
            raise ValueError("Zero batteries deployed; cannot dispatch fleet")

        b = self.settings["battery"]
        self.groups = {}
        for row in self.stock:
            if row["BESSSystems2028"] <= 0:
                continue
            params = BatteryParameters(
                energy_kWh=row["BatteryEnergy_kWh"],
                power_kW=row["BatteryPower_kW"],
                round_trip_efficiency=float(b["round_trip_efficiency"]),
                soc_min=float(b["soc_min"]),
                soc_max=float(b["soc_max"]),
                temperature_model_enabled=bool(b.get("temperature_model_enabled", True)),
            )
            self.groups[row["HousingType"]] = {
                "count": int(row["BESSSystems2028"]),
                "params": params,
                "state": None,
            }
        self.history: list[dict[str, Any]] = []
        self.reset()

    def reset(self, soc_initial: float | None = None, ambient_C: float | None = None) -> None:
        """Restart fleet and remove previous dispatch history, explicitly."""
        settings_b = self.settings["battery"]
        soc = float(settings_b["soc_initial"] if soc_initial is None else soc_initial)
        temp = float(settings_b.get("ambient_C", 25) if ambient_C is None else ambient_C)
        for group in self.groups.values():
            group["state"] = initialize_battery(group["params"], soc, temp)
        self.history = []

    @property
    def stored_energy_MWh(self) -> float:
        """Actual internal stored DC energy, including the SOC reserve."""
        return sum(
            grp["state"].energy_kWh * grp["count"] / 1000
            for grp in self.groups.values()
        )

    @property
    def soc(self) -> float:
        """Energy-capacity-weighted mean SOC of the fleet."""
        return self.stored_energy_MWh / self.nominal_energy_MWh

    def _fraction(self, name: str, override: float | None) -> float:
        value = (
            self.settings["simulation"].get(name, 1.0)
            if override is None else override
        )
        value = float(value)
        if not (math.isfinite(value) and 0 <= value <= 1):
            raise ValueError(f"{name} must be between 0 and 1")
        return value

    def step(
        self,
        *,
        net_load_MW: float | None = None,
        power_command_MW: float | None = None,
        dt_hours: float | None = None,
        ambient_C: float | None = None,
        charge_power_fraction: float | None = None,
        discharge_power_fraction: float | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        """Advance all residential batteries by EXACTLY ONE interval.

        net_load_MW > 0 means grid deficit; < 0 means renewable surplus.
        power_command_MW > 0 means battery discharge; < 0 means charge.
        Fractions limit automatic net-load-following REQUESTS, not SOC change
        or percent of individual batteries participating. External commands
        bypass the fractions but NEVER bypass battery physical constraints.

        Notes: `settings['simulation']['mode']` determines how the standalone
        example runner supplies signals. The reusable `.step()` method works
        whenever either net load or command is supplied, even if that setting
        is `stock_only`. The grid team may call it directly in its own loop.
        """
        if net_load_MW is None and power_command_MW is None:
            raise ValueError("Supply net_load_MW or power_command_MW")
        if net_load_MW is not None and not math.isfinite(float(net_load_MW)):
            raise ValueError("net_load_MW must be finite")
        if power_command_MW is not None and not math.isfinite(float(power_command_MW)):
            raise ValueError("power_command_MW must be finite")

        sim = self.settings["simulation"]
        dt = (float(sim["timestep_minutes"]) / 60 if dt_hours is None
              else float(dt_hours))
        temperature = (float(self.settings["battery"].get("ambient_C", 25))
                       if ambient_C is None else float(ambient_C))
        if not (math.isfinite(dt) and dt > 0 and math.isfinite(temperature)):
            raise ValueError("Expected positive finite timestep and finite ambient_C")

        if power_command_MW is not None:
            requested = float(power_command_MW)
        else:
            net = float(net_load_MW)
            min_surplus = float(sim.get("minimum_surplus_MW", 0))
            min_deficit = float(sim.get("minimum_deficit_MW", 0))
            if not (min_surplus >= 0 and min_deficit >= 0):
                raise ValueError("Dispatch deadbands must be nonnegative")
            if net < -min_surplus:
                fraction = self._fraction("charge_power_fraction", charge_power_fraction)
                requested = -min(-net, self.rated_power_MW * fraction)
            elif net > min_deficit:
                fraction = self._fraction("discharge_power_fraction", discharge_power_fraction)
                requested = min(net, self.rated_power_MW * fraction)
            else:
                requested = 0.0

        # Determine feasible AC power at the START of this interval.
        # Allocate across housing categories according to their available
        # power, allowing partly full/empty cohorts to be bypassed.
        discharging = requested >= 0
        capacities = {}
        for name, grp in self.groups.items():
            capacities[name] = grp["count"] * available_power_kW(
                grp["params"], grp["state"], dt, discharging=discharging
            ) / 1000
        total_available = sum(capacities.values())
        feasible_request = min(abs(requested), total_available)

        e_before = self.stored_energy_MWh
        actual_mw = 0.0
        losses_mwh = 0.0
        details = {}
        for name, grp in self.groups.items():
            group_request_mw = (feasible_request * capacities[name] / total_available
                                if total_available > 0 else 0.0)
            signed_per_battery_kw = (1 if discharging else -1) * (
                group_request_mw * 1000 / grp["count"]
            )
            response = battery_step(
                grp["params"], grp["state"], signed_per_battery_kw, dt, temperature
            )
            actual_mw += response["P_actual_kW"] * grp["count"] / 1000
            losses_mwh += response["conversion_loss_kWh"] * grp["count"] / 1000
            details[name] = {
                "SOC": response["SOC"],
                "T_cell_C": response["T_cell_C"],
                "P_actual_MW": response["P_actual_kW"] * grp["count"] / 1000,
            }

        e_after = self.stored_energy_MWh
        weighted_temp = sum(
            details[name]["T_cell_C"] * grp["params"].energy_kWh * grp["count"]
            for name, grp in self.groups.items()
        ) / (self.nominal_energy_MWh * 1000)

        result = {
            "Step": len(self.history) + 1,
            "Datetime": "" if timestamp is None else str(timestamp),
            "P_requested_MW": requested,
            "P_actual_MW": actual_mw,
            "P_unfulfilled_MW": requested - actual_mw,
            "AvailablePower_MW_before": total_available,
            "E_stored_MWh": e_after,
            "SOC": e_after / self.nominal_energy_MWh,
            "T_mean_C": weighted_temp,
            "AC_conversion_loss_MWh": losses_mwh,
            "P_remaining_MW": (None if net_load_MW is None
                               else float(net_load_MW) - actual_mw),
        }
        # Check fleet conservation independently of individual-group checks.
        ac_charge = max(0.0, -actual_mw) * dt
        ac_discharge = max(0.0, actual_mw) * dt
        if abs((e_after - e_before) - (ac_charge - ac_discharge - losses_mwh)) > 1e-7:
            raise ArithmeticError("Fleet energy balance failed")

        self.history.append(result)
        return {**result, "by_housing_type": details}

    def export_csvs(self, output_dir: str | Path = "outputs") -> None:
        """Write optional documentation/history CSVs AFTER simulation.

        The battery does not require a dispatch CSV as an input. The grid
        team can instead consume `.step()` results directly in its loop.
        """
        output_dir = Path(output_dir)
        if not output_dir.is_absolute():
            output_dir = Path(__file__).resolve().parent / output_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        datasets = {
            "residential_bess_stock.csv": self.stock,
            "residential_bess_adoption.csv": self.adoption,
            "residential_bess_dispatch.csv": self.history,
        }
        for filename, rows in datasets.items():
            if not rows:
                continue
            with (output_dir / filename).open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
