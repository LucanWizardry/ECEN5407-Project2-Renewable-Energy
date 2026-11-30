
"""Optional standalone runner for the residential BESS Python component.

Use this to demonstrate/test the battery without the team's grid software.
The grid-integrated workflow instead imports `ResidentialBESS` and calls
`.step()` once per five-minute timestep, with the grid team reading all
renewable-generation and load CSVs separately.

Modes (settings.json -> simulation.mode):
  stock_only          : compute installed battery stock; no dispatch inputs
  net_load_following  : CSV Datetime,NetLoad_MW (generation already subtracted)
  external_command    : CSV Datetime,BESS_Command_MW (positive = discharge)

Optional CSV column: Ambient_C. No PV-generation code is present.
Outputs are CSVs written AFTER the run, not required as dispatch inputs.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

from residential_bess import ResidentialBESS

PROJECT_DIR = Path(__file__).resolve().parent


def main() -> None:
    bess = ResidentialBESS(PROJECT_DIR / "settings.json")
    sim = bess.settings["simulation"]
    mode = sim.get("mode", "stock_only")
    output_dir = PROJECT_DIR / sim.get("output_dir", "outputs")

    if mode not in {"stock_only", "net_load_following", "external_command"}:
        raise ValueError(f"Unknown simulation mode: {mode}")

    if mode != "stock_only":
        input_file = PROJECT_DIR / sim["input_csv"]
        required = "NetLoad_MW" if mode == "net_load_following" else "BESS_Command_MW"
        previous_time = None
        expected_step = timedelta(minutes=float(sim["timestep_minutes"]))

        with input_file.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or not {"Datetime", required}.issubset(reader.fieldnames):
                raise ValueError(f"CSV requires Datetime and {required} columns")

            for row in reader:
                timestamp = datetime.fromisoformat(row["Datetime"])
                if previous_time is not None and timestamp - previous_time != expected_step:
                    raise ValueError("CSV timestamps must be consecutive 5-minute intervals")
                previous_time = timestamp
                ambient = (
                    float(row["Ambient_C"]) if row.get("Ambient_C") not in (None, "")
                    else float(bess.settings["battery"].get("ambient_C", 25.0))
                )
                args = {
                    "timestamp": row["Datetime"],
                    "ambient_C": ambient,
                }
                if mode == "net_load_following":
                    args["net_load_MW"] = float(row["NetLoad_MW"])
                else:
                    args["power_command_MW"] = float(row["BESS_Command_MW"])
                bess.step(**args)

    bess.export_csvs(output_dir)

    summary = {
        "mode": mode,
        "PV_installed_buildings_2028": sum(r["PVSystems2028"] for r in bess.stock),
        "BESS_installed_sites_2028": sum(r["BESSSystems2028"] for r in bess.stock),
        "BESS_rated_power_MW": bess.rated_power_MW,
        "BESS_nominal_energy_MWh": bess.nominal_energy_MWh,
        "BESS_initial_SOC": bess.settings["battery"]["soc_initial"],
        "BESS_final_SOC": bess.soc,
        "simulated_intervals": len(bess.history),
        "AC_conversion_losses_MWh": sum(r["AC_conversion_loss_MWh"] for r in bess.history),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\nSan Diego residential BESS model complete")
    print(f"Mode: {mode}")
    print(f"PV-adopted buildings: {summary['PV_installed_buildings_2028']:,}")
    print(f"Battery installations: {summary['BESS_installed_sites_2028']:,}")
    print(f"Battery power: {bess.rated_power_MW:.3f} MW")
    print(f"Battery nominal energy: {bess.nominal_energy_MWh:.3f} MWh")
    print(f"Simulated intervals: {len(bess.history):,}")
    print(f"Results written to: {output_dir}")


if __name__ == "__main__":
    main()
