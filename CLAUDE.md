# CLAUDE.md

Guidance for Claude Code (claude.ai/code) in this repository.

## What it is

`pfauto`: a Python library to automate DIgSILENT PowerFactory 2026 SP3 through its Python API, mainly in engine mode (PowerFactory without GUI, driven by an external script). It works with any grid: names, lists and limits of a particular grid go in `config/settings.toml` or are passed as parameters, never hard-coded. Code, comments, messages and docs in English.

Personal environment notes (licence, local PowerFactory projects) live in `CLAUDE.local.md` (not versioned).

## Environment

- **Python 3.12 only**: `powerfactory.pyd` (in `<install_dir>\Python\3.12`) loads only in 3.12; that folder holds the module, not an interpreter. `connection.connect()` checks the version. Use the repository venv: `.venv\Scripts\python.exe` (`pip install -e .[dev,pp]`).
- **Configuration**: `config/settings.toml` (ignored by git; copy it from `config/settings.example.toml`, which is used while the local file does not exist). `PFAUTO_CONFIG` overrides the path. `config.ROOT` is `Path(__file__).parents[2]`: it works from the repository or with an editable install.
- Engine mode needs a free licence and the PowerFactory GUI closed. **Error 4002** in `GetApplicationExt()` = GUI open: ask the user to close it; never kill the process (unsaved changes).
- No licence -> `connect()` raises `RuntimeError` ("No PowerFactory licence found"): an environment problem, not a code bug.

## Commands

```powershell
.venv\Scripts\python.exe -m pytest                              # unit tests, no PF
.venv\Scripts\python.exe -m pytest tests/test_reference.py::test_power_balance   # a single test
.venv\Scripts\python.exe scripts/validate_two_bus.py            # end-to-end with PF; exit 0 = passed
$env:PFAUTO_PF = "1"; .venv\Scripts\python.exe -m pytest -m integration
```

Scripts in `scripts/` (all take `--project` and `--study-case`; those that loop over scenarios take `--scenario` (repeatable) or `--all-scenarios`; results go to `output/`; `--help` for the rest):
- `check_limits.py`: load flow + voltages/loadings/cos φ/interconnection vs `[limits]`; exit 2 = violations
- `run_n1.py`: N-1 (regenerates the study case contingencies); exit 2 = some not secure
- `run_short_circuit.py`: Ik'' vs breaking capacity in `[short_circuit]`; exit 2 = exceeded
- `scenario_report.py`: LF, limits, losses, demand (+N-1 with `--n1`) of all scenarios -> HTML + Excel
- `check_demand.py` / `check_design.py`: optional checks from `[demand]` / `[design]` (`check_demand --fix` writes to the model)
- `export_grid.py` (JSON), `export_tables.py` (components, dispatch), `export_pandapower.py` (+ comparison with PF), `export_pfd.py` (export + re-import + LF comparison)
- `prune.py`, `run_opf.py`, `quasi_dynamic.py`, `opf_hours.py`
- `layout_diagram.py`, `inspect_diagram.py`, `fit_labels.py`, `copy_labels.py`: single-line diagram
- `rename_elements.py --table x.csv`, `explore_commands.py`
- `gui/export_grid_pf.py`: same as `export_grid.py`, run from the GUI (ComPython)

Scripts that write to the model only preview unless given `--apply`. Projects listed in `[protection]` are never written (`never`) or need `--confirm` (`confirm`); diagrams in `diagrams` are never touched (`project.check_write_allowed`).

After touching `connection.py`, `project.py`, `calculations/` or `models/`, run `validate_two_bus.py`: it proves that the chain connection -> model -> calculation -> reading still works.

## Architecture

- **`app` is passed explicitly** to every library function, so the same code runs in engine mode (`connection.connect()`, `scripts/*.py`) and in the GUI (`powerfactory.GetApplication()`, `scripts/gui/*.py`, which add `src/` to `sys.path` and drop `pfauto.*` from `sys.modules` because the embedded interpreter caches them).
- **Script helpers** (`cli.py`): the common options (`add_project_args`, `add_scenario_args`, `add_output_arg`, `add_apply_arg`, `add_confirm_arg`), `open_project(args, cfg)`, `each_scenario(app, args)`, `output_path`, `check_write` ([protection]) and `safe_name`. New scripts use them; keep each script's `--help` text stable. The `sys.path` line stays in each script (it must run before `pfauto` can be imported).
- **Configuration** (`config.py`): `settings.toml` -> frozen dataclasses (`Limits`, `Demand`, `Design`, `Protection`, `Technologies`, `Res`, `Series`, `ShortCircuit`). Missing sections take neutral defaults; `None` disables a check. `[technologies]` maps generator name prefixes to technologies and minimum stable generation.
- **Reading attributes** (`attributes.py`): `attribute()` strict, raises (calculation results); `get()` returns `None` silently (exports; also hides typos); `first_attribute()` tries candidates and reports which worked (new PF versions).
- **Attribute names**: never guess them; they are class- and version-specific. Verified ones: `docs/verified_attributes.md` (update it when verifying a new one). PF behaviour that is easy to get wrong: `docs/powerfactory_notes.md`.
- **Validation case** (`models/two_bus.py` + `reference/analytic.py`): `validate()` rebuilds the project `pfauto_validation_two_bus` (`project.recreate_project`) and compares with `solve_two_bus`. Line with C' = B' = 0 and constant P/Q load so that it can be solved analytically. Losses = `m:P:bus1 + m:P:bus2` (PF: power positive out of the bus into the element). `tests/test_reference.py` holds values from a real PF 2026 SP3 run: do not change them without re-validating with PF.
- **Limits** (`analysis/limits.py`): `analyze_load_flow(app, lim)` -> `LoadFlowResult` (DataFrames `buses`, `branches`, `generators`, `interconnections`; `violations`, `ok`). States in English (`OK`/`LOW`/`HIGH`/`OVERLOAD`/`LOW_PF`/`OVER_P`/`OVER_Q`). `lim.n1()` gives the contingency limits (`loading_max_n1_pct`, voltage band per level with `kv_ehv`). De-energised buses go to `deenergized`, not to the table (no false undervoltages).
- **N-1** (`calculations/contingencies.py` + `analysis/n1.py`): `prepare_contingencies` deletes all `ComOutage`s of the study case `ComSimoutage` and regenerates them with `ComNmink` (in-service elements only; the outage of a single step-up transformer also trips the generators it isolates, `isolated_generators`). `analyze_n1` runs each one (`ComOutage.Execute()` + `app.IsLdfValid()`), reads it with `lim.n1()`, classifies islands (`ISLANDED_LOAD` = violation / `GENERATOR_DISCONNECTED` = not) and recomputes the base case at the end. Generator cos φ does not count in N-1 (`NOT_COUNTED_IN_N1`). Do not regenerate contingencies from the GUI.
- **Scenarios** (`project.py`): `iter_scenarios(app)` restores the active one and avoids re-activating the active one (PF error). After editing data call `save_active_scenario(app)`. Unsaved scenario changes are NOT reliably discarded.
- **Temporary changes** (`models/temporary.py`): `temporary_changes()` restores by writing the old values back (pruning, OPF, quasi-dynamic); `snapshot`/`restore_snapshot` for setpoints.
- **Reinforcements** (`models/reinforcements.py`): `duplicate`, `new_line`, `change_type`, `move`, `delete`; idempotent; they create cubicles, not buses; the diagram is not updated.
- **Single-line diagram** (`diagram/`): only moves existing symbols (`points`, `rCenterX/Y`, `iRot`, `rSizeX`, `sSymNam`); creating `IntGrf*` from scratch does not work. Positions are saved to `output/diagram/` before writing (`--restore`). `layout.py` is pure (no PF, tested) and assumes bus names "<kV> <Site>" (`site_of`). Labels: `labels.py` (`fit_diagram`, `copy_labels`, each with a restore log).
- **Time series / quasi-dynamic** (`timeseries/`, `calculations/qds.py`, `calculations/quasi_dynamic.py`): merit-order dispatch, `ComStatsim` with `ChaTime` characteristics (deleted when done, `iStudyTime` restored), or one LF per hour from Python. Only units in service in the scenario are dispatched.
- **Load-flow options**: keep `iopt_lim = 1` in `ComLdf` (reactive limits); with 0, SVS and generators exceed their Q limits silently.
- **Demand** (`analysis/demand.py`): a load's category comes from its **name** (`industrial_pattern`, default "Ind"), not from its cos φ.
- **Tests without PF**: fake objects in `tests/fake_pf.py` (`Obj`, `App`, `cub`) and the invented grid in `tests/fictitious_grid.py`. No test reads the real `settings.toml` or names from a real grid.
- **Output**: `output/` (git-ignored, like `*.pfd`). Result columns, states and JSON keys (`buses`, `lines`, `P_MW`...) are in English and stable: consumers depend on them.

## Known limitations

- The single-line diagram cannot be created by script; engine mode has no graphics board (export PDFs from the GUI).
- `Delete()` moves projects to the PF recycle bin; `project.purge_from_recycle_bin` removes them for good (the validation does it with its own project).
- `export_grid()` only includes objects relevant for the active study case and skips `ElmTr3` and series elements.

## Rules

- Before calling a change done: `pytest` and `validate_two_bus.py`.
- Modifying a PF model (loads, dispatch, types, calculation options): confirm with the user first, save the previous values to `output/` so it can be undone, and save the active scenario. Test on a copy of the project.
- Nothing grid-specific hard-coded: parameters or `settings.toml`.
