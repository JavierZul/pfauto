# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.7.0] - 2026-12-20

### Added

- **PV curves** (`pfauto pv-curve`, `analysis.voltage_stability.pv_curve`):
  every load in service (or those of `--load`, a name pattern) is scaled by
  a loading factor lambda, P and Q together, until the load flow no longer
  converges; a bisection locates the nose (maximum loadability) to
  `--tolerance`. The extra demand goes to the slack or, with `--dispatch
  proportional`, to the generators in service pro rata. Reports the margin
  to the nose and to the first violation against `[limits]` that the
  starting case did not have, the weakest bus, a CSV with the voltage of
  every bus at every point and a PNG of the weakest buses. Loads and
  setpoints are restored by writing the old values back. A factor that
  does not converge is tried a second time from the last good point, and
  the first new violation is located by bisection to `--tolerance` too.
- **QV curves** (`pfauto qv-curve --bus X`, `analysis.voltage_stability.qv_curve`):
  a temporary static generator with P = 0 and a ±10000 Mvar range controls
  the voltage of the bus; its setpoint is swept down and up from the
  operating voltage and the Q it injects is recorded. The reactive margin
  is minus the minimum of the curve (states `STABLE`, `NO_MARGIN`,
  `BOTTOM_NOT_REACHED`, `NOT_CONVERGED`). Automatic tap changers
  (`ElmTr2`) are locked at the tap of the starting load flow during the
  sweep (`--free-taps` to leave them); a bus whose voltage a generator
  controls is skipped (`CONTROLLED_BUS`), and so is one controlled by an
  SVS unless `--freeze-controllers` holds the SVS at its present Q. The
  probe is deleted, also from the recycle bin.
- `[voltage_stability]` in `settings.toml` (`config.VoltageStability`):
  steps, ranges and optional minimum margins (`pv_margin_min_pct`,
  `qv_margin_min_mvar`; exit code 2 below them).
- `reference.analytic.pv_nose_two_bus` and `qv_two_bus`: exact nose and QV
  curve of the two-bus radial. Checked on PowerFactory: nose 3.43701 vs
  3.43715 (−0.004 %), QV margin 118.357 vs 118.36 Mvar, worst Q difference
  along the curve 0.001 Mvar.
- `analysis.hosting_capacity.probe_generator` takes the probe name.

## [0.6.1] - 2026-12-20

### Added

- `pfauto export-pandapower` (`export.pandapower_net.build_net`) now exports
  three-winding transformers (`ElmTr3` -> `trafo3w`; uk and copper losses
  per pair of windings, phase shifts, one tap changer), shunts (`ElmShnt` ->
  `shunt`; capacitor and reactor with their steps, R-L-C from the load-flow
  results) and series reactors and capacitors (`ElmSind`/`ElmScap` ->
  `impedance`; a bypassed capacitor becomes a closed bus-bus switch). What
  is approximated or left out raises an `ExportWarning`, printed by the
  command. The comparison with PF also covers three-winding transformers
  and series elements, and the pandapower losses include them. Checked on
  PowerFactory: with the tap at the terminals PF and pandapower agree
  exactly; with PF's default tap at the star point an off-neutral tap
  leaves about 0.003 pu (warned). `trafo3w_losses(app)` gives the
  `runpp(trafo3w_losses=...)` that matches PF's magnetising branch
  (`TypTr3.i3loc`), used by the command.
- `pfauto export-tables`: new sheets "Transformers 3W", "Series elements"
  and, per scenario, "Shunts" (type, rated kV, steps, Q injected).
- **"No convergence" in RMS simulations**: `RmsSession.run` clears the
  output window before the run and keeps its lines (`messages`);
  `analysis.dynamics.simulation_check` flags "No convergence" messages, a
  run that stopped before `tstop` and non-finite signals as
  `NO_CONVERGENCE`, with the time of the first message
  (`t_first_no_convergence_s`; PF keeps going after it and its signals are
  then meaningless, e.g. −25 Hz). `transient-stability` and
  `frequency-response` add the columns `simulation`,
  `no_convergence_warnings`, `t_first_no_convergence_s` and `t_end_s`; a
  fault run that did not converge is not counted as stable (also in the
  `--cct` bisection) and `frequency-response` adds `NO_CONVERGENCE` to every
  status. Both print a warning and exit with code 2.

### Changed

- `analysis.dynamics.frequency_response` returns a third item, the
  simulation check.

### Fixed

- `export.tables.svs_table` no longer fails on a grid without SVS.

## [0.6.0] - 2026-12-07

### Added

- **RMS dynamic simulation**: `calculations.rms.rms_session` runs ComInc +
  ComSim with its own events folder and result object (deleted afterwards,
  also from the recycle bin, after `app.ResetCalculation()`), restores the
  ComInc/ComSim options and removes the `IntScn` that ComInc creates. Events:
  three-phase fault (`EvtShc`) cleared by removing it or by taking the
  faulted element out of service (`EvtOutage`), and element outages.
- `pfauto transient-stability`: three-phase fault on a bus or line, one
  simulation per clearing time (`--clear-ms`), stable unless a synchronous
  machine slips a pole (`s:outofstep`), largest rotor-angle swing, and the
  critical clearing time by bisection (`--cct`).
- `pfauto frequency-response`: trip of a generator; nadir, time of the
  nadir, RoCoF over a window and final frequency per bus and on average,
  against the new `[dynamics]` section (`f_nadir_min_hz` 49.2,
  `rocof_max_hz_s` 1.0, `f_steady_min_hz` 49.8 by default). Warns when an
  external grid has infinite inertia.

### Documentation

- `docs/verified_attributes.md` (RMS simulation) and
  `docs/powerfactory_notes.md` (RMS traps): ComInc/ComSim options, events,
  result reading, signals, and the cases where ComSim returns 0 although the
  result is useless.

## [0.5.0] - 2026-12-07

### Added

- **Grid strength**: `pfauto grid-strength` (`analysis.grid_strength`)
  computes the short-circuit ratio SCR = Sk'' / rated P at each bus where
  in-service static generators connect, with maximum and minimum currents
  (three-phase, IEC 60909), leaving out the plants' own contribution
  (`Ikss3PF`/`Ikss1PF`/`Ikss2PF` set to 0 during the run and restored). A bus
  with SCR (minimum currents) below `[short_circuit] scr_min` (default 3) is
  `WEAK`; exit code 2.
- `pfauto run-short-circuit --fault 3ph|2ph|2ph-g|1ph` (repeatable) and
  `--minimum`; `calculations.short_circuit.shc_options(fault, currents)` and
  `FAULT_TYPES`; `analysis.short_circuit.short_circuit_table(app, sc, fault,
  currents)` reads the faulted phases of two-phase faults (`m:Ikss:B`/`:C`)
  and always reports Sk'' as √3·Un·Ik''. Minimum currents get the state
  `NOT_CHECKED` (not compared with the breaking capacity). The three-phase
  maximum keeps its output file name `shc_<scenario>.csv`.

### Documentation

- `docs/verified_attributes.md`: ComShc fault-type strings (a wrong string
  silently computes a three-phase fault), results of unbalanced faults per
  phase, zero-sequence and minimum-current data of `ElmXnet`/`TypLne`, and
  how an `ElmGenstat` contributes to IEC 60909 short circuits, checked
  against textbook values on the two-bus case.

## [0.4.0] - 2026-12-07

### Added

- **Hosting capacity**: `pfauto hosting-capacity` (`analysis.hosting_capacity`)
  connects a temporary static generator (cos φ = 1) at each bus and raises
  its P until a violation appears that the starting case did not have
  (voltage, loading, interconnection or no convergence), with a coarse scan
  and a bisection to `step_mw`. `--n1` repeats the search requiring a
  secure N-1. Buses by name (`--bus`), by level (`--kv`) or every busbar in
  service; settings in the new `[hosting_capacity]` section (`max_mw`,
  `step_mw`, `kv_levels`). The probe is deleted afterwards, also from the
  recycle bin, and the scenario is not saved. Results per bus: `hc_mw`,
  `status` (`OK`, `ABOVE_MAX`, `NONE_FITS`, `SKIPPED`), `limited_by` and the
  N-1 equivalents.
- `pfauto export-grid` (`export.grid_json.export_grid`): new keys, after the
  existing ones, `transformers_3w` (ElmTr3: buses, parallel units, type, MVA
  and kV per winding), `series_reactors` (ElmSind: buses, kV, rated kA, R, X)
  and `series_capacitors` (ElmScap: buses, kV, rated kA, X, bypassed); the
  `shunts` entries also have `type` ("capacitor", "reactor", "R-L-C" or
  the raw `shtype`), `kV`, `Mvar_per_step`, `steps_max` and `steps_active`.
  The existing keys and fields do not change.

### Documentation

- `docs/verified_attributes.md`: verified in PowerFactory 2026 SP3 the
  attributes that were pending (`ElmSvs.qsetp` and the `i_ctrl` modes,
  `plini` on PC loads recomputing `qlini` also inside an operation scenario,
  `ElmShnt` names and results) and the names of `ElmTr3`/`TypTr3`, `ElmSind`
  and `ElmScap` (connections, ratings, results), for a later export of those
  elements. Nothing is pending verification.

## [0.3.1] - 2026-12-07

### Changed

- `run_short_circuit` (and `pfauto run-short-circuit`) now sets the `ComShc`
  to IEC 60909, three-phase, maximum currents at every bus
  (`IEC_MAX_OPTIONS`, verified in PowerFactory 2026 SP3) instead of using the
  study case options; a new study case uses VDE 0102. The options are restored
  afterwards. Ik'' of the two-bus case still matches the analytic reference.
- `run_opf` (and `pfauto run-opf`) now sets the `ComOpf` to an AC OPF with
  minimum losses, generator P and Q controls (no taps or shunts) and loading,
  voltage and generator P/Q constraints (`LOSS_OPTIONS`, verified), restoring
  the study case options afterwards.

### Added

- `project.delete_for_good(app, obj)`: deletes an object and removes from the
  PowerFactory recycle bin only the entry that deletion created.

### Fixed

- `pfauto export-pfd` no longer leaves copies in the PowerFactory recycle bin
  (the previous re-imported project and the temporary export/import commands
  are removed for good).
- `pfauto export-pfd` failed for project names longer than 22 characters:
  PowerFactory cuts names to 40 characters, so the copy
  "<project> - pfd import test" could not be found again (and repeated runs
  left more copies). The project part of the name is now shortened to fit.

## [0.3.0] - 2026-11-29

### Changed

- **The command-line scripts are now commands of the package.** After
  `pip install -e .` they run as `pfauto <command>` from any folder (or as
  `python -m pfauto <command>`), with the old script names in kebab-case:
  `scripts/check_limits.py` -> `pfauto check-limits`, `scripts/run_n1.py` ->
  `pfauto run-n1`, `scripts/validate_two_bus.py` -> `pfauto validate-two-bus`,
  and so on. `pfauto --help` lists them. Options, outputs and exit codes are
  unchanged; only the program name in `--help` and the references to other
  scripts in help texts and messages change.
- The code of each script moved to `pfauto.commands.<name>` (`main(argv)`), so
  it no longer adds `src/` to `sys.path`. The `scripts/*.py` files are removed;
  `scripts/gui/export_grid_pf.py` stays, because it runs inside the
  PowerFactory GUI, whose interpreter does not see the virtual environment.
- `validate-two-bus` and `explore-commands` now accept `--help` and reject
  unknown arguments (before, any argument was ignored and PowerFactory started).

## [0.2.0] - 2026-11-29

First public release: a library to automate DIgSILENT PowerFactory 2026 SP3
through its Python API, mainly in engine mode. Grid-specific names and limits
live in `config/settings.toml` (or are passed as parameters), never in the code.

### Added

- **Connection and projects**: engine-mode connection with Python version and
  licence checks; project activation, scenario iteration that restores the
  active scenario, and write protection for listed projects and diagrams
  (`[protection]`).
- **Load flow and limits**: voltage, loading, generator cos φ and
  interconnection checks per operation scenario, with stable English result
  columns and states (`OK`, `LOW`, `HIGH`, `OVERLOAD`, ...).
- **N-1 contingency analysis**: regeneration of the study case contingencies,
  tripping of generators isolated by a step-up transformer outage, island
  classification and separate N-1 limits.
- **Short circuit**: three-phase Ik'' at every bus against breaking capacities.
- **Optimal power flow** (minimum losses) compared with the manual dispatch.
- **Quasi-dynamic simulation** of hourly load / wind / solar series (native
  `ComStatsim` or one load flow per hour), with merit-order dispatch.
- **Pruning**: which lines, transformers or units can be removed without
  violations (one by one or greedy).
- **Checks** of demand composition (`[demand]`) and design requirements
  (`[design]`).
- **Exports**: grid JSON, component and dispatch tables (Excel/CSV), a
  multi-scenario HTML/Excel report, pandapower (with load-flow comparison) and
  `.pfd` (with re-import and comparison).
- **Single-line diagram tools**: rearrange existing symbols, widen and copy
  labels, each with a restore log.
- **Model changes**: reinforcements (duplicate, new line, change type, move,
  delete), element renaming from a CSV table and temporary changes that are
  written back afterwards.
- **Validation**: a two-bus case compared with an analytic solution
  (`scripts/validate_two_bus.py`), which cleans up after itself in the
  PowerFactory recycle bin.
- **Command-line scripts** in `scripts/` sharing common options
  (`--project`, `--study-case`, `--scenario`, `--all-scenarios`, `--apply`,
  `--confirm`) through `pfauto.cli`.
- Unit tests that need no PowerFactory (fake objects and an invented grid),
  run in GitHub Actions on Windows and Ubuntu.

[Unreleased]: https://github.com/JavierZul/pfauto/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/JavierZul/pfauto/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/JavierZul/pfauto/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/JavierZul/pfauto/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/JavierZul/pfauto/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/JavierZul/pfauto/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/JavierZul/pfauto/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/JavierZul/pfauto/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/JavierZul/pfauto/releases/tag/v0.2.0
