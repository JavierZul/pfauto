# PowerFactory notes

Behaviour of PowerFactory 2026 SP3 learned while building pfauto. Attribute
names are in `verified_attributes.md`; this file collects the traps that are
not obvious from the documentation.

## Environment

- **Python 3.12 only.** `powerfactory.pyd` (in
  `<install_dir>\Python\3.12`) is a compiled module for that version; the
  folder contains the module, not an interpreter. `connection.connect()`
  checks the version and fails with a clear message.
- **Error 4002 in `GetApplicationExt()`** means the PowerFactory GUI is open,
  even with no project loaded. Close it completely. Do not kill the process:
  it may hold unsaved changes.
- **No licence**: `connect()` raises `RuntimeError` with "No PowerFactory
  licence found". With a network licence this usually means no VPN / no
  access to the licence server, or the GUI holding the licence.
- **Recycle bin**: `Delete()` moves projects to the PF recycle bin (the
  user's `RecBin` folder), each inside an `IntRecycle` entry; deleting that
  entry removes it for good (`project.purge_from_recycle_bin`, used by
  `pfauto validate-two-bus` so that it does not leave copies). Deleted
  commands go there too (a `CompfdExport` shows up as class `ComPfdexport`):
  `project.delete_for_good(app, obj)` deletes an object and removes only the
  entry that deletion created (`pfauto export-pfd` uses it).
- **Object names are cut to 40 characters**: setting a longer `loc_name`
  keeps the first 40, and if that name is taken PF makes it unique
  (`...(1)`). Searching later by the full name finds nothing: shorten names
  built by script yourself (`export-pfd` does it for its copy).
- **Embedded GUI interpreter** (ComPython) keeps imported modules between
  runs: scripts in `scripts/gui/` remove `pfauto.*` from `sys.modules` so that
  code changes apply without restarting PF.
- **No graphics board in engine mode**: `app.GetGraphicsBoard()` returns
  `None`; diagrams cannot be exported to PDF/images from a script. Export them
  from the GUI.

## Load flow

- **Keep `ComLdf.iopt_lim = 1`** (respect reactive power limits). With 0,
  SVS and generators exceed their Q limits silently: in a test grid, ±50 Mvar
  SVS ended up supplying more than 700 Mvar and every check looked fine
  without being so.
- **Transformer voltage setpoints**: the regulator band is `usp_low` /
  `usp_up`. When changing `usetp`, move the band too; otherwise the setpoint
  can fall outside its own band and the LF does not converge. Transformers
  and SVS regulating the same area should share the same setpoint.
- **Several machines in `constv` on the same bus** (for example synchronous
  condensers) may not converge: keep one in voltage control and the others
  with fixed Q.
- **Resizing a transformer type**: change only `strn`. Writing `pcutr` by
  hand left `uktr`/`x1pu` at 0 and no load flow converged.
- `ElmSym.pgini = 0` is stored as 1e-10: compare with a tolerance.
- Power sign convention: P and Q are positive when flowing out of the bus
  into the element (`m:P:bus1`). Losses of a branch = `m:P:bus1 + m:P:bus2`.

## Operation scenarios

- Loads, dispatch, `outserv` and switches are stored **per scenario**; line
  types, lengths and the load input mode (`mode_inp`) are common.
- `IntScenario.Activate()` returns an error if the scenario is already active:
  `project.iter_scenarios()` and `activate_scenario()` handle it.
- After writing scenario data call `project.save_active_scenario(app)`.
- **Unsaved changes are NOT reliably discarded** when switching scenario: a
  scenario was left with the last variant tried. Do not rely on discarding;
  `models.temporary.temporary_changes()` restores by writing the old values
  back.
- Switches (`StaSwitch.on_off`) are scenario data and must be read in
  addition to `outserv` (an element "in service" may be disconnected by an
  open cubicle switch).

## Contingency analysis (N-1)

- `ComNmink` with `iopt_cmd = 1` creates one `ComOutage` per element, **also
  for elements out of service**. `prepare_contingencies` filters them. Do not
  regenerate contingencies from the GUI (Execute in Contingency Definition):
  it creates them for out-of-service elements too.
- `ComOutage.Execute()` returns 0 even when the load flow does not converge:
  check `app.IsLdfValid()`.
- **Outage of a single step-up transformer**: PF leaves the generator alone on
  its bus and keeps that island energised; the main grid is solved as if the
  generator's power were still arriving, or the case does not converge.
  Losing the only step-up is equivalent to losing the plant, so
  `prepare_contingencies` adds to the transformer contingency the generators
  it isolates (`isolated_generators`).
- A generating unit modelled as one element with several parallel units
  (`ngnum`, `nlnum` = 2) is tripped as a whole. To study N-1 per circuit or
  per unit, model each line or unit as a separate element.

## Short circuit

- **The `ComShc` of a new study case uses VDE 0102 (`iopt_mde = 0`), not
  IEC 60909 (`iopt_mde = 1`)**. Both gave the same Ik'' in the grids tried,
  but the report says "VDE 0102" and other results may differ.
  `calculations.short_circuit.run_short_circuit` sets IEC 60909, three-phase,
  maximum currents at every bus, and restores the options afterwards.
- **A minimum-current run (`iopt_cur = 1`) gives slightly different Ik''
  depending on whether a maximum run came before it in the same session**
  (PF 2026 SP3, test grid, 2026-12-07): the first minimum runs after
  activating the project agree with each other, and every minimum run after
  any maximum run agrees with the others, but the two sets differ by up to
  0.07 % (e.g. 20.698 vs 20.684 kA). The ComShc options read before and
  after are identical and a new session starts again from the first set, so
  nothing is written to the model; the cause was not found. The maximum
  results do not depend on the order. `grid-strength` runs maximum then
  minimum; `run-short-circuit --minimum` runs only minimum.
- A single-phase fault on the LV side of a YNd step-up transformer has a
  zero-sequence path only through the generator connected there: with the
  generator in service Ik1'' was 3-14 % above Ik3'' on the test grid; with
  it out of service Ik1'' = 0 (the row is kept, with 0).

## Single-line diagram

- Creating `IntGrfnet` / `IntGrf` / `IntGrfcon` from scratch does not work
  reliably: do not try. Moving the symbols that already exist does work
  (`rCenterX/Y`, `iRot`, `rSizeX`, `points`, `sSymNam`).
- Write the polyline through `points`; writing `rX`/`rY` creates points at
  (−1, −1).
- Diagram coordinates have y pointing up.
- Name labels are cut to 9-12 characters by default ("OHL132 Ab.."):
  `pfauto fit-labels` widens them to the full name.
- `reinforcements` functions change the grid only: when moving or deleting an
  element the old symbol stays in the diagram and has to be removed by hand
  (graphic object only).
