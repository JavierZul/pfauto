"""Export the grid of the active project to JSON from the PowerFactory GUI.

Run INSIDE PowerFactory as a Python script (ComPython) with the project and
the study case active. Writes output/grid_export.json in the repository (or
the folder configured in config/settings.toml).

For engine mode use scripts/export_grid.py.
"""

import sys
from pathlib import Path

import powerfactory

# Repository root. If PowerFactory does not define __file__ when running the
# script, give the path in the environment variable PFAUTO_ROOT.
try:
    ROOT = Path(__file__).resolve().parents[2]
except NameError:
    import os
    if "PFAUTO_ROOT" not in os.environ:
        raise RuntimeError("Set the environment variable PFAUTO_ROOT to the repository folder")
    ROOT = Path(os.environ["PFAUTO_ROOT"])

if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

# The embedded GUI interpreter keeps modules between runs: unload them so that
# changes in pfauto apply without restarting PF.
for module in [m for m in sys.modules if m == "pfauto" or m.startswith("pfauto.")]:
    del sys.modules[module]

from pfauto import config  # noqa: E402
from pfauto.export.grid_json import (  # noqa: E402
    buses_without_gps, export_grid, save_json, summary)

app = powerfactory.GetApplication()
app.ClearOutputWindow()

data = export_grid(app)
path = save_json(data, config.output_dir(config.load()) / "grid_export.json")

app.PrintPlain(f"Exported to: {path}")
for line in summary(data):
    app.PrintPlain(line)
no_gps = buses_without_gps(data)
if no_gps:
    app.PrintWarn("Buses without GPS coordinates: " + ", ".join(no_gps))
