"""Export the network of a PowerFactory project to JSON in engine mode.

Usage:

    python scripts/export_grid.py --project "MyProject"
    python scripts/export_grid.py --project "MyProject" --study-case "Base Case" --output output/x.json

By default it writes output/grid_export.json.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import cli, config  # noqa: E402
from pfauto.export.grid_json import (  # noqa: E402
    buses_without_gps, export_grid, save_json, summary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cli.add_project_args(parser, project_help="PowerFactory project name",
                         study_case_help="study case to activate (default: the last active one)")
    cli.add_output_arg(parser, help="output JSON file (default: output/grid_export.json)")
    args = parser.parse_args()

    cfg = config.load()
    output = cli.output_path(args, cfg, "grid_export.json")

    app = cli.open_project(args, cfg)

    data = export_grid(app)
    path = save_json(data, output)

    print(f"Exported to: {path}")
    print("\n".join(summary(data)))
    no_gps = buses_without_gps(data)
    if no_gps:
        print("WARNING: buses without GPS coordinates: " + ", ".join(no_gps))
    return 0


if __name__ == "__main__":
    sys.exit(main())
