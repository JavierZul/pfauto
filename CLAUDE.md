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
.venv\Scripts\pfauto.exe validate-two-bus                     # end-to-end with PF; exit 0 = passed
$env:PFAUTO_PF = "1"; .venv\Scripts\python.exe -m pytest -m integration
```

Command-line tools: `pfauto <command>` (installed by `pip install -e .` in `.venv\Scripts\pfauto.exe`; also `python -m pfauto <command>`; `pfauto --help` lists them). All take `--project` and `--study-case`; those that loop over scenarios take `--scenario` (repeatable) or `--all-scenarios`; results go to `output/`; `pfauto <command> --help` for the rest:
- `check-limits`: load flow + voltages/loadings/cos φ/interconnection vs `[limits]`; exit 2 = violations
- `run-n1`: N-1 (regenerates the study case contingencies); exit 2 = some not secure
- `run-short-circuit`: Ik'' vs breaking capacity in `[short_circuit]` (`--fault 3ph|2ph|2ph-g|1ph`, `--minimum`); exit 2 = exceeded
- `grid-strength`: SCR (Sk''/rated MW) at the buses with `ElmGenstat`, max and min currents, own contribution left out; exit 2 = weak (`scr_min`)
- `scenario-report`: LF, limits, losses, demand (+N-1 with `--n1`) of all scenarios -> HTML + Excel
- `check-demand` / `check-design`: optional checks from `[demand]` / `[design]` (`check-demand --fix` writes to the model)
- `export-grid` (JSON), `export-tables` (components incl. `ElmTr3`/series elements, dispatch, shunts), `export-pandapower` (+ comparison with PF; `ElmTr3` -> trafo3w, `ElmShnt` -> shunt, `ElmSind`/`ElmScap` -> impedance), `export-pfd` (export + re-import + LF comparison)
- `hosting-capacity`: MW of new generation that fit at each bus (temporary probe generator, deleted afterwards); `--n1` also with a secure N-1
- `pv-curve [--load "Ind*"] [--dispatch slack|proportional]` / `qv-curve --bus X`: voltage stability (loads scaled to the nose of the PV curve; voltage-controlling probe for the QV curve); exit 2 = margin below `[voltage_stability]`
- `transient-stability --fault X [--clear-ms ..] [--trip-line] [--cct]` / `frequency-response --trip G`: RMS simulation (own events/results, deleted afterwards); exit 2 = unstable / frequency limits of `[dynamics]` / `NO_CONVERGENCE`
- `prune`, `run-opf`, `quasi-dynamic`, `opf-hours`
- `layout-diagram`, `inspect-diagram`, `fit-labels`, `copy-labels`: single-line diagram
- `rename-elements --table x.csv`, `explore-commands`, `validate-two-bus`
- `scripts/gui/export_grid_pf.py`: same as `export-grid`, run from the GUI (ComPython); not a `pfauto` command

Commands that write to the model only preview unless given `--apply`. Projects listed in `[protection]` are never written (`never`) or need `--confirm` (`confirm`); diagrams in `diagrams` are never touched (`project.check_write_allowed`).

After touching `connection.py`, `project.py`, `calculations/` or `models/`, run `pfauto validate-two-bus`: it proves that the chain connection -> model -> calculation -> reading still works.

## Architecture

- **`app` is passed explicitly** to every library function, so the same code runs in engine mode (`connection.connect()`, `pfauto` commands) and in the GUI (`powerfactory.GetApplication()`, `scripts/gui/*.py`, which add `src/` to `sys.path` and drop `pfauto.*` from `sys.modules` because the embedded interpreter caches them).
- **Commands** (`commands/`, `__main__.py`): one module per command (`run-n1` -> `commands/run_n1.py`), each with `main(argv=None) -> int` (exit codes: 0 OK, 2 violations or wrong options, 1 error). `__main__.main` dispatches the first argument and passes the rest unchanged; it is the `pfauto` entry point in `[project.scripts]`. A new command needs its module and an entry in `commands.COMMANDS` (summary for `pfauto --help`; `tests/test_commands.py` checks both match). Modules are imported only when their command runs.
- **Command helpers** (`cli.py`): `command_parser(__name__, __doc__)` (prog "pfauto <command>", first docstring line as description), the common options (`add_project_args`, `add_scenario_args`, `add_output_arg`, `add_apply_arg`, `add_confirm_arg`), `open_project(args, cfg)`, `each_scenario(app, args)`, `output_path`, `check_write` ([protection]) and `safe_name`. New commands use them; keep each command's `--help` text stable.
- **Configuration** (`config.py`): `settings.toml` -> frozen dataclasses (`Limits`, `Demand`, `Design`, `Protection`, `Technologies`, `Res`, `Series`, `ShortCircuit`, `HostingCapacity`, `VoltageStability`, `Dynamics`). Missing sections take neutral defaults; `None` disables a check. `[technologies]` maps generator name prefixes to technologies and minimum stable generation.
- **Reading attributes** (`attributes.py`): `attribute()` strict, raises (calculation results); `get()` returns `None` silently (exports; also hides typos); `first_attribute()` tries candidates and reports which worked (new PF versions).
- **Attribute names**: never guess them; they are class- and version-specific. Verified ones: `docs/verified_attributes.md` (update it when verifying a new one). PF behaviour that is easy to get wrong: `docs/powerfactory_notes.md`.
- **Validation case** (`models/two_bus.py` + `reference/analytic.py`): `validate()` rebuilds the project `pfauto_validation_two_bus` (`project.recreate_project`) and compares with `solve_two_bus`. Line with C' = B' = 0 and constant P/Q load so that it can be solved analytically. Losses = `m:P:bus1 + m:P:bus2` (PF: power positive out of the bus into the element). `tests/test_reference.py` holds values from a real PF 2026 SP3 run: do not change them without re-validating with PF.
- **Limits** (`analysis/limits.py`): `analyze_load_flow(app, lim)` -> `LoadFlowResult` (DataFrames `buses`, `branches`, `generators`, `interconnections`; `violations`, `ok`). States in English (`OK`/`LOW`/`HIGH`/`OVERLOAD`/`LOW_PF`/`OVER_P`/`OVER_Q`). `lim.n1()` gives the contingency limits (`loading_max_n1_pct`, voltage band per level with `kv_ehv`). De-energised buses go to `deenergized`, not to the table (no false undervoltages).
- **N-1** (`calculations/contingencies.py` + `analysis/n1.py`): `prepare_contingencies` deletes all `ComOutage`s of the study case `ComSimoutage` and regenerates them with `ComNmink` (in-service elements only; the outage of a single step-up transformer also trips the generators it isolates, `isolated_generators`). `analyze_n1` runs each one (`ComOutage.Execute()` + `app.IsLdfValid()`), reads it with `lim.n1()`, classifies islands (`ISLANDED_LOAD` = violation / `GENERATOR_DISCONNECTED` = not) and recomputes the base case at the end. Generator cos φ does not count in N-1 (`NOT_COUNTED_IN_N1`). Do not regenerate contingencies from the GUI.
- **Scenarios** (`project.py`): `iter_scenarios(app)` restores the active one and avoids re-activating the active one (PF error). After editing data call `save_active_scenario(app)`. Unsaved scenario changes are NOT reliably discarded.
- **Hosting capacity** (`analysis/hosting_capacity.py`): a temporary `ElmGenstat` (cos φ = 1, `PROBE_NAME`) at each bus, P raised by a coarse scan + bisection (`search_capacity`, pure and tested) until a violation that the starting case did not have (new (element, state) pairs; existing ones do not limit). Slack balances. With N-1, contingencies are prepared once and the search runs again below the N capacity. The probe and its cubicle are removed with `project.delete_for_good`.
- **Voltage stability** (`analysis/voltage_stability.py`): PV: `LoadScaler` writes `plini` (and `qlini` unless `mode_inp = "PC"`) times lambda through `temporary_changes`, optionally shifting generator `pgini` pro rata (`dispatch="proportional"`); `trace_pv` (pure) steps lambda up and bisects to the last converged point (the nose); after a failed LF the last good point is solved again before the next try. Margins to the nose and to the first new violation (same new-violation logic as hosting capacity). QV: a temporary `ElmGenstat` (`QV_PROBE_NAME`, `PROBE_MVA`, `q_min`/`q_max` ±1, `av_mode = constv`) sweeps `usetp` down and up from the operating voltage; `freeze` locks `ElmTr2` automatic taps at `c:nntap` (they fight the probe) and, with `freeze_controllers`, holds a local SVS at its Q; a bus controlled by a generator (or an unfrozen SVS) is `CONTROLLED_BUS` (two voltage controllers on one bus: no convergence). `qv_summary` (pure): margin = −min Q. PF also has native `ComPvcurves`/`ComQvcurves`/`ComVstab` (not used, names unexplored). `reference/analytic.py` has the two-bus nose and QV curve used to check PF.
- **Short circuit** (`calculations/short_circuit.py`, `analysis/short_circuit.py`, `analysis/grid_strength.py`): `shc_options(fault, currents)` gives IEC 60909 options; only the four `FAULT_TYPES` strings (PF silently computes three-phase for any other). Unbalanced faults: attributes without suffix are phase A, so two-phase faults read `:B`/`:C`; PF's unbalanced `m:Skss` is per phase, the table shows √3·Un·Ik''. In IEC 60909 an `ElmGenstat` only contributes `Ikss3PF`/`Ikss1PF`/`Ikss2PF`.
- **RMS simulation** (`calculations/rms.py`, `analysis/dynamics.py`): `rms_session(app)` creates its own `IntEvt` and `ElmRes`, points `ComInc.p_event`/`p_resvar` to them, and at the end calls `app.ResetCalculation()` (events cannot be deleted otherwise), deletes them and the `IntScn` that `ComInc` creates, and restores the options. Faults with `EvtShc` (`i_shc` 0, clear 4), trips with `EvtOutage` (`EvtSwitch` needs breakers). `ComSim` returns 0 even after a pole slip or "No convergence": stability = `s:outofstep`, run quality = `simulation_check` (output window + signals); a run that did not converge is never counted as stable. The time column is uneven: interpolate. Pure parts (`stability_summary`, `frequency_metrics`, `critical_time`, `simulation_check`, `case_result`) tested.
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
- `ComSim` returns 0 even when the RMS run did not converge: `RmsSession.run` clears the output window and keeps its lines (`messages`), and `analysis.dynamics.simulation_check` flags "No convergence" lines, a run that stopped early or non-finite signals (`NO_CONVERGENCE`). Clearing the window is fine in engine mode; RMS is not run from the GUI scripts.
- `export_grid()` only includes objects relevant for the active study case. `export-pandapower` keeps one tap changer per `ElmTr3` (pandapower has one) and takes R-L-C shunts (`shtype` 0) from the LF results; both raise an `ExportWarning`.

## Rules

- Before calling a change done: `pytest` and `pfauto validate-two-bus`.
- Modifying a PF model (loads, dispatch, types, calculation options): confirm with the user first, save the previous values to `output/` so it can be undone, and save the active scenario. Test on a copy of the project.
- Nothing grid-specific hard-coded: parameters or `settings.toml`.
