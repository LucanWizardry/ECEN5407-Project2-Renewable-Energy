
"""One-timestep physics for an AC-coupled residential LFP battery.

Independent of solar generation, grid dispatch, and housing adoption.
All power values are AC-side kW. Positive = discharging to grid;
negative = charging from grid. Energy values are stored DC-side kWh.

Temperature model / derating curves are *illustrative assumptions* and
must not be interpreted as manufacturer-certified performance. There is
no permanent capacity fade, standby loss, or calendar aging.

Standard-library Python only (no numpy/pandas required).
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import exp, isfinite, sqrt


@dataclass(frozen=True)
class BatteryParameters:
    """Rated specifications of ONE installation (not the entire fleet)."""

    energy_kWh: float
    power_kW: float
    round_trip_efficiency: float = 0.85
    soc_min: float = 0.10
    soc_max: float = 0.90
    temperature_model_enabled: bool = True

    def __post_init__(self) -> None:
        if not (isfinite(self.energy_kWh) and self.energy_kWh > 0):
            raise ValueError("energy_kWh must be positive and finite")
        if not (isfinite(self.power_kW) and self.power_kW > 0):
            raise ValueError("power_kW must be positive and finite")
        if not (0 < self.round_trip_efficiency <= 1):
            raise ValueError("round_trip_efficiency must be in (0, 1]")
        if not (0 <= self.soc_min < self.soc_max <= 1):
            raise ValueError("Expected 0 <= soc_min < soc_max <= 1")

    @property
    def eta_direction(self) -> float:
        """Equal charge and discharge efficiencies: eta^2 = eta_RT."""
        return sqrt(self.round_trip_efficiency)


@dataclass
class BatteryState:
    """Mutable state of ONE representative battery; persists across calls."""

    energy_kWh: float
    temperature_C: float
    equivalent_full_cycles: float = 0.0


def initialize_battery(
    params: BatteryParameters,
    soc_initial: float = 0.50,
    ambient_C: float = 25.0,
) -> BatteryState:
    """Start one representative battery at an allowed state of charge."""
    if not (params.soc_min <= soc_initial <= params.soc_max):
        raise ValueError("Initial SOC must lie within the configured SOC limits")
    if not isfinite(ambient_C):
        raise ValueError("ambient_C must be finite")
    return BatteryState(params.energy_kWh * soc_initial, float(ambient_C))


def _interpolate(x: float, xp: tuple[float, ...], yp: tuple[float, ...]) -> float:
    """Piecewise-linear interpolation, holding end-point values outside table."""
    if x <= xp[0]:
        return yp[0]
    if x >= xp[-1]:
        return yp[-1]
    i = bisect_right(xp, x) - 1
    f = (x - xp[i]) / (xp[i + 1] - xp[i])
    return yp[i] + f * (yp[i + 1] - yp[i])


# Preliminary LFP derating assumptions. Replace with vendor data if available.
_T_CAP = (-40, -20, -10, 0, 25, 40, 55)
_F_CAP = (0.466, 0.748, 0.881, 0.976, 1.0, 1.0, 1.0)
_T_PWR = (-40, -20, -10, 0, 5, 10, 25, 40, 45, 50)
_F_CH = (0.0, 0.0, 0.0, 0.0, 0.25, 0.60, 1.0, 1.0, 0.50, 0.0)
_F_DIS = (0.0, 0.30, 0.50, 0.75, 0.82, 0.90, 1.0, 1.0, 0.50, 0.0)


def available_power_kW(
    params: BatteryParameters,
    state: BatteryState,
    dt_hours: float,
    *,
    discharging: bool,
) -> float:
    """Maximum feasible AC power magnitude this timestep (kW).

    Includes AC power rating, energy headroom, SOC limits, and provisional
    temperature derating. This function does NOT mutate the state.
    """
    if not (isfinite(dt_hours) and dt_hours > 0):
        raise ValueError("dt_hours must be positive and finite")

    eta = params.eta_direction
    e_min = params.energy_kWh * params.soc_min
    e_max = params.energy_kWh * params.soc_max
    temperature_C = state.temperature_C

    if params.temperature_model_enabled:
        cap_factor = _interpolate(temperature_C, _T_CAP, _F_CAP)
        power_factor = _interpolate(
            temperature_C, _T_PWR, _F_DIS if discharging else _F_CH
        )
    else:
        cap_factor = 1.0
        power_factor = 1.0

    p_temp = params.power_kW * power_factor
    if discharging:
        # Reduced temporary access to the SOC window in the cold.
        e_floor = e_max - cap_factor * (e_max - e_min)
        p_energy = max(0.0, state.energy_kWh - e_floor) * eta / dt_hours
    else:
        p_energy = max(0.0, e_max - state.energy_kWh) / (eta * dt_hours)

    return max(0.0, min(p_temp, p_energy))


def battery_step(
    params: BatteryParameters,
    state: BatteryState,
    power_command_kW: float,
    dt_hours: float,
    ambient_C: float = 25.0,
) -> dict[str, float]:
    """Execute one interval and MUTATE `state` in place.

    Inputs
    ------
    power_command_kW: positive discharge; negative charge (AC connection).
    dt_hours: 5 minutes = 5/60 hours for this project.
    ambient_C: battery enclosure's surrounding temperature, not always
        outdoor air temperature (e.g., conditioned garage).

    Returns
    -------
    Dictionary of feasible AC output, SOC, DC stored energy, thermal state,
    conversion losses, and cumulative equivalent full cycles.
    """
    if not isfinite(power_command_kW) or not isfinite(ambient_C):
        raise ValueError("Command and ambient temperature must be finite")
    if not (isfinite(dt_hours) and dt_hours > 0):
        raise ValueError("dt_hours must be positive and finite")

    eta = params.eta_direction
    previous_energy = state.energy_kWh

    if power_command_kW >= 0:
        feasible = available_power_kW(params, state, dt_hours, discharging=True)
        p_actual = min(power_command_kW, feasible)
        delta_e = -p_actual * dt_hours / eta
        state.equivalent_full_cycles += (-delta_e) / params.energy_kWh
        ac_loss_kWh = (-delta_e) - p_actual * dt_hours
    else:
        feasible = available_power_kW(params, state, dt_hours, discharging=False)
        p_actual = -min(-power_command_kW, feasible)
        delta_e = -p_actual * dt_hours * eta
        ac_loss_kWh = (-p_actual) * dt_hours - delta_e

    state.energy_kWh = previous_energy + delta_e
    e_min = params.energy_kWh * params.soc_min
    e_max = params.energy_kWh * params.soc_max
    if not e_min - 1e-8 <= state.energy_kWh <= e_max + 1e-8:
        raise ArithmeticError("Battery energy escaped the SOC limits")
    state.energy_kWh = min(e_max, max(e_min, state.energy_kWh))

    # Simple cell-only heat estimate. The balance of AC/DC conversion loss
    # occurs outside the battery cells (e.g., PCS) and is not counted as heat
    # within the modeled enclosure.
    eta_cell = max(0.97, eta)  # ensures converter efficiency <= 100%
    eta_converter = eta / eta_cell
    if p_actual < 0:  # AC -> converter -> cell
        heat_W = (-p_actual) * 1000 * eta_converter * (1 - eta_cell)
    else:  # stored DC energy -> cell -> converter -> AC
        heat_W = p_actual * 1000 / eta * (1 - eta_cell)

    if params.temperature_model_enabled:
        # Lumped thermal approximation for a reference 13.5-kWh enclosure.
        # Heat capacity scales with energy rating; surface area follows
        # volume^(2/3). These are *assumed*, not manufacturer specifications.
        scale = params.energy_kWh / 13.5
        c_thermal_J_K = (120.0 * scale) * 900.0
        surface_m2 = 2.0 * scale ** (2.0 / 3.0)
        ua_W_K = 7.5 * surface_m2
        equilibrium_C = ambient_C + heat_W / ua_W_K
        state.temperature_C = equilibrium_C + (
            state.temperature_C - equilibrium_C
        ) * exp(-ua_W_K * (dt_hours * 3600) / c_thermal_J_K)
    else:
        state.temperature_C = ambient_C

    return {
        "P_command_kW": float(power_command_kW),
        "P_actual_kW": p_actual,
        "P_unfulfilled_kW": power_command_kW - p_actual,
        "E_stored_kWh": state.energy_kWh,
        "SOC": state.energy_kWh / params.energy_kWh,
        "T_cell_C": state.temperature_C,
        "conversion_loss_kWh": max(0.0, ac_loss_kWh),
        "heat_W": heat_W,
        "equivalent_full_cycles": state.equivalent_full_cycles,
    }
