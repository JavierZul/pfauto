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

from pfauto import config  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.export.grid_json import (  # noqa: E402
    buses_without_gps, export_grid, save_json, summary)
from pfauto.project import activate_project  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True, help="PowerFactory project name")
    parser.add_argument("--study-case", default=None,
                        help="study case to activate (default: the last active one)")
    parser.add_argument("--output", default=None,
                        help="output JSON file (default: output/grid_export.json)")
    args = parser.parse_args()

    cfg = config.load()
    output = Path(args.output) if args.output else config.output_dir(cfg) / "grid_export.json"

    app = connect(cfg)
    activate_project(app, args.project, args.study_case)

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
