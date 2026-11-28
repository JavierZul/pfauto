# pfauto

[![tests](https://github.com/JavierZul/pfauto/actions/workflows/tests.yml/badge.svg)](https://github.com/JavierZul/pfauto/actions/workflows/tests.yml)

Python library to automate **DIgSILENT PowerFactory 2026 SP3** through its
Python API, mainly in *engine mode* (PowerFactory without GUI, driven by an
external script).

It works with any grid: names, lists and limits of a particular grid go in
`config/settings.toml` or are passed as parameters, never hard-coded.

What it does:

- load flow and check of voltage, loading, generator cos φ and
  interconnection limits, per operation scenario;
- N-1 contingency analysis (generation of the contingencies, islanding,
  limits for N-1);
- three-phase short circuit against breaking capacities;
- optimal power flow (minimum losses) and quasi-dynamic simulation of hourly
  load / wind / solar series;
- automatic pruning (which lines, transformers or units can be removed
  without violations);
- checks of demand composition and design requirements;
- exports: JSON, component and dispatch tables (Excel/CSV), a multi-scenario
  HTML/Excel report, pandapower, `.pfd`;
- single-line diagram tools: rearrange existing symbols, widen and move
  labels;
- a two-bus validation case compared with an analytic solution.

## Requirements

- PowerFactory 2026 SP3 and a licence (for engine mode, the GUI must be
  **closed**: error 4002 otherwise).
- **Python 3.12**: `powerfactory.pyd` is compiled for that version only.

## Installation

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev,pp]
copy config\settings.example.toml config\settings.toml
```

`pp` installs pandapower (only needed by `export_pandapower.py`). Edit
`config/settings.toml` (ignored by git):

- `[powerfactory] install_dir`: the PowerFactory installation folder;
- `[limits]`: voltage band, loading limit, optional cos φ and
  interconnection limits, N-1 limits;
- `[protection]`: projects the scripts must never modify (`never`), may modify
  only with `--confirm` (`confirm`), and diagrams never to touch;
- optional sections (`[technologies]`, `[demand]`, `[design]`, `[res]`,
  `[series]`, `[quasi_dynamic]`): see the commented examples. A limit or
  requirement that is not set is not checked.

While `config/settings.toml` does not exist, the example file is used. The
environment variable `PFAUTO_CONFIG` points to another file.

## Usage

First check the whole chain (connection → model → calculation → reading):

```powershell
.venv\Scripts\python.exe scripts/validate_two_bus.py     # exit 0 = passed
```

It rebuilds the project `pfauto_validation_two_bus` and compares the load flow
with the analytic solution.

Every script takes `--project` (and `--study-case`); those that loop over
scenarios take `--scenario` (repeatable) or `--all-scenarios`. Results go to
`output/`. Scripts that write to the model only show what they would do unless
given `--apply`. `--help` lists the options of each one.

| Script | What it does |
|---|---|
| `check_limits.py` | Load flow + voltage/loading/cos φ/interconnection limits → CSV; exit 2 = violations |
| `run_n1.py` | N-1 analysis (regenerates the contingencies of the study case); exit 2 = some not secure |
| `run_short_circuit.py` | Ik'' at every bus against the breaking capacity in `[short_circuit]`; exit 2 = exceeded |
| `scenario_report.py` | LF, limits, losses and demand (+ N-1 with `--n1`) of every scenario → HTML + Excel |
| `check_demand.py` | Demand total, residential/industrial split and cos φ per load (`[demand]`); `--fix` corrects cos φ |
| `check_design.py` | Design requirements (`[design]`): buses, km of lines and cable, step-up ratios, load nodes |
| `export_grid.py` | Grid of the active study case → JSON |
| `export_tables.py` | Components, dispatch (P/Q per unit), loads and summary per scenario → Excel + CSV |
| `export_pandapower.py` | Grid → pandapower JSON, with a load-flow comparison against PF |
| `export_pfd.py` | Project → `.pfd`, re-imported and compared scenario by scenario |
| `prune.py` | Which elements can be removed without violations (one by one or greedy) |
| `run_opf.py` | OPF (minimum losses) against the manual dispatch; does not write to the model |
| `quasi_dynamic.py` | Hourly series of load and RES in PF (native `ComStatsim` or one LF per hour) |
| `opf_hours.py` | OPF in the hours of a quasi-dynamic run that did not comply |
| `layout_diagram.py` | Rearranges a single-line diagram by moving existing symbols |
| `inspect_diagram.py` | Dumps the graphic objects of a diagram (read only) |
| `fit_labels.py` | Widens name labels so that PF does not cut the names |
| `copy_labels.py` | Copies labels (names and result boxes) between diagrams |
| `rename_elements.py` | Renames elements from a CSV table (`class,current,new`) |
| `explore_commands.py` | Checks which commands the licence includes (short circuit, OPF, QDS) |

Example:

```powershell
.venv\Scripts\python.exe scripts/check_limits.py --project "My grid" --all-scenarios
.venv\Scripts\python.exe scripts/run_n1.py --project "My grid" --scenario "Peak load"
```

From the GUI: create a ComPython pointing to `scripts/gui/export_grid_pf.py`
and run it with the project active.

### As a library

```python
from pfauto import config, connection, project
from pfauto.analysis.limits import analyze_load_flow

app = connection.connect()
project.activate_project(app, "My grid")
lim = config.limits(config.load())
for scenario in project.iter_scenarios(app):
    result = analyze_load_flow(app, lim)
    print(scenario.loc_name, "OK" if result.ok else result.violations)
```

The PowerFactory application object `app` is always passed explicitly, so the
same code runs in engine mode (`connection.connect()`) and inside the GUI
(`powerfactory.GetApplication()`).

## Tests

```powershell
.venv\Scripts\python.exe -m pytest                    # no PowerFactory needed
$env:PFAUTO_PF = "1"; .venv\Scripts\python.exe -m pytest -m integration
```

Unit tests use fake PowerFactory objects (`tests/fake_pf.py`) and an invented
grid (`tests/fictitious_grid.py`).

## Structure

```
src/pfauto/
  connection.py   attributes.py   project.py   config.py   changes.py   comparison.py
  calculations/   load flow, contingencies, short circuit, OPF, QDS, quasi-dynamic
  analysis/       limits, N-1, demand, design, pruning, short circuit
  models/         two-bus case, reinforcements, temporary changes, renaming
  reference/      analytic solvers independent of PowerFactory
  export/         JSON, tables, report, pandapower
  diagram/        single-line diagram layout and labels
  timeseries/     load / wind / solar series, dispatch, voltage schedule
scripts/          command-line tools (and scripts/gui/ for ComPython)
docs/             verified attribute names and PowerFactory notes
config/           settings.example.toml
tests/
```

## Documentation

- `docs/verified_attributes.md`: PowerFactory attribute names checked in real
  runs (they are class- and version-specific: never guess them).
- `docs/powerfactory_notes.md`: PowerFactory behaviour that is easy to get
  wrong (reactive limits, scenarios, contingencies, diagrams).

## Known limitations

- Single-line diagrams cannot be created by script, only rearranged; diagrams
  cannot be exported to PDF in engine mode.
- `export_grid()` skips `ElmTr3` and series elements.

## Disclaimer

pfauto is an independent project, not affiliated with or endorsed by
DIgSILENT GmbH. PowerFactory and its Python module are not included: you need
your own installation and licence.

## License

MIT: see [LICENSE](LICENSE).
