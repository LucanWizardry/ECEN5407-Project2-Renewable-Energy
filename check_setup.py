
"""
check_setup.py

San Diego Residential Battery Energy Storage Model

Purpose
-------
Verify that Python can locate and read the project's
settings.json file.

This script performs basic input checks before the
residential adoption and battery simulation models
are implemented.

Run
---
Open this file in VS Code and click "Run Python File".

Dependencies
------------
Python standard library only.
"""

import json
from pathlib import Path


def main():
    """Load settings and perform preliminary validation."""

    # Locate settings.json relative to this script.
    # This works even if VS Code's terminal is opened
    # from a different working directory.
    project_dir = Path(__file__).resolve().parent
    settings_path = project_dir / "settings.json"

    if not settings_path.exists():
        raise FileNotFoundError(
            f"Configuration not found: {settings_path}"
        )

    with settings_path.open("r", encoding="utf-8") as file:
        settings = json.load(file)

    housing = settings["housing"]
    adoption = settings["adoption"]
    battery = settings["battery"]
    simulation = settings["simulation"]

    # Check basic parameter ranges.
    scale = float(housing["utility_scale"])

    assert 0 < scale <= 1, "Invalid utility scale."

    assert 0 < battery["round_trip_efficiency"] <= 1

    assert (
        0 <= battery["soc_min"]
        < battery["soc_initial"]
        < battery["soc_max"]
        <= 1
    ), "Invalid SOC limits."

    for key in (
        "charge_power_fraction",
        "discharge_power_fraction"
    ):
        fraction = float(simulation[key])

        assert 0 <= fraction <= 1, (
            f"{key} must be between 0 and 1."
        )

    # Display preliminary project information.
    print("\nSAN DIEGO RESIDENTIAL BESS")
    print("---------------------------")

    print(f"Utility scale: {scale:.0%}")
    print(
        f"Adoption years: "
        f"{adoption['start_year']}-"
        f"{adoption['end_year']}"
    )

    print(
        f"Housing categories: "
        f"{len(housing['categories'])}"
    )

    print(
        f"Charge power limit: "
        f"{simulation['charge_power_fraction']:.0%}"
    )

    print(
        f"Discharge power limit: "
        f"{simulation['discharge_power_fraction']:.0%}"
    )

    print(
        f"Dispatch mode: "
        f"{simulation['mode']}"
    )

    print("\nConfiguration loaded successfully.")


if __name__ == "__main__":
    main()
