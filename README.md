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

The installation adds the `pfauto` command to the virtual environment. Activate
it (`.venv\Scripts\Activate.ps1`) to run `pfauto` from any folder, or call
`.venv\Scripts\pfauto.exe` directly; `python -m pfauto` works too. With the
editable install (`-e`) the configuration and the `output/` folder are still
the ones of the repository, whatever the current folder.

`pp` installs pandapower (only needed by `pfauto export-pandapower`). Edit
`config/settings.toml` (ignored by git):

- `[powerfactory] install_dir`: the PowerFactory installation folder;
- `[limits]`: voltage band, loading limit, optional cos φ and
  interconnection limits, N-1 limits;
- `[protection]`: projects the commands must never modify (`never`), may modify
  only with `--confirm` (`confirm`), and diagrams never to touch;
- optional sections (`[technologies]`, `[demand]`, `[design]`, `[res]`,
  `[series]`, `[quasi_dynamic]`): see the commented examples. A limit or
  requirement that is not set is not checked.

While `config/settings.toml` does not exist, the example file is used. The
environment variable `PFAUTO_CONFIG` points to another file.

## Usage

First check the whole chain (connection → model → calculation → reading):

```powershell
pfauto validate-two-bus     # exit 0 = passed
```

It rebuilds the project `pfauto_validation_two_bus` and compares the load flow
with the analytic solution.

`pfauto --help` lists the commands and `pfauto <command> --help` the options of
each one. Every command takes `--project` (and `--study-case`); those that loop
over scenarios take `--scenario` (repeatable) or `--all-scenarios`. Results go
to `output/`. Commands that write to the model only show what they would do
unless given `--apply`.

| Command | What it does |
|---|---|
| `check-limits` | Load flow + voltage/loading/cos φ/interconnection limits → CSV; exit 2 = violations |
| `run-n1` | N-1 analysis (regenerates the contingencies of the study case); exit 2 = some not secure |
| `run-short-circuit` | Ik'' at every bus against the breaking capacity in `[short_circuit]` (three-phase by default; `--fault 2ph/2ph-g/1ph`, `--minimum`); exit 2 = exceeded |
| `grid-strength` | Short-circuit ratio (SCR) at the connection points of the RES, with maximum and minimum currents; exit 2 = weak grid |
| `scenario-report` | LF, limits, losses and demand (+ N-1 with `--n1`) of every scenario → HTML + Excel |
| `check-demand` | Demand total, residential/industrial split and cos φ per load (`[demand]`); `--fix` corrects cos φ |
| `check-design` | Design requirements (`[design]`): buses, km of lines and cable, step-up ratios, load nodes |
| `export-grid` | Grid of the active study case → JSON |
| `export-tables` | Components (including three-winding transformers and series elements), dispatch (P/Q per unit), loads, shunts and summary per scenario → Excel + CSV |
| `export-pandapower` | Grid → pandapower JSON, with a load-flow comparison against PF |
| `export-pfd` | Project → `.pfd`, re-imported and compared scenario by scenario |
| `hosting-capacity` | MW of new generation (cos φ = 1) that fit at each bus before a new violation, in N and optionally N-1 → CSV |
| `pv-curve` | PV curve: loads scaled up (P and Q together) until voltage collapse; loadability margin to the nose and to the first new violation, voltages of the weakest buses → CSV + PNG |
| `qv-curve` | QV curve at chosen buses (temporary voltage-controlling probe); reactive power margin before voltage collapse → CSV + PNG |
| `transient-stability` | RMS: three-phase fault on a bus or line, stable or not for each clearing time, critical clearing time (`--cct`); runs that do not converge are flagged |
| `frequency-response` | RMS: trip of a generator; frequency nadir, RoCoF and final value against `[dynamics]`; runs that do not converge are flagged |
| `prune` | Which elements can be removed without violations (one by one or greedy) |
| `run-opf` | OPF (minimum losses) against the manual dispatch; does not write to the model |
| `quasi-dynamic` | Hourly series of load and RES in PF (native `ComStatsim` or one LF per hour) |
| `opf-hours` | OPF in the hours of a quasi-dynamic run that did not comply |
| `layout-diagram` | Rearranges a single-line diagram by moving existing symbols |
| `inspect-diagram` | Dumps the graphic objects of a diagram (read only) |
| `fit-labels` | Widens name labels so that PF does not cut the names |
| `copy-labels` | Copies labels (names and result boxes) between diagrams |
| `rename-elements` | Renames elements from a CSV table (`class,current,new`) |
| `explore-commands` | Checks which commands the licence includes (short circuit, OPF, QDS) |

Example:

```powershell
pfauto check-limits --project "My grid" --all-scenarios
pfauto run-n1 --project "My grid" --scenario "Peak load"
```

From the GUI: create a ComPython pointing to `scripts/gui/export_grid_pf.py`
and run it with the project active. It is a plain script, not a `pfauto`
command: the interpreter embedded in PowerFactory does not see the virtual
environment, so the script adds `src/` to its path itself.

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
  commands/       the `pfauto <command>` tools, one module each
scripts/gui/      scripts run inside the PowerFactory GUI (ComPython)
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
- `export-pandapower` exports one tap changer per three-winding transformer
  (pandapower has only one) and shunts of type R-L-C only from load-flow
  results; it prints a note when that happens.

## Disclaimer

pfauto is an independent project, not affiliated with or endorsed by
DIgSILENT GmbH. PowerFactory and its Python module are not included: you need
your own installation and licence.

## License

MIT: see [LICENSE](LICENSE).
