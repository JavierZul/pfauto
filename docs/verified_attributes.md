# Verified attributes

PowerFactory attribute names checked in real runs. When you change version,
run `pfauto validate-two-bus` again and update these tables. To explore a
doubtful name, use `pfauto.attributes.first_attribute` with several
candidates.

"Test grid" below means a real transmission model of about 50 buses, 40
two-winding transformers, 7 operation scenarios and around 120 N-1
contingencies, used to verify the library beyond the two-bus case.

## PowerFactory 2026 SP3

### Load-flow results (verified 2026-11-09)

| Class | Attribute | Meaning |
|---|---|---|
| `ElmTerm` | `m:u` | Voltage [pu] |
| `ElmTerm` | `m:phiu` | Voltage angle [deg] |
| `ElmLne` | `m:P:bus1`, `m:P:bus2` | P at each end [MW]; positive when flowing out of the bus into the line |
| `ElmLne` | `m:Q:bus1`, `m:Q:bus2` | Q at each end [Mvar]; same sign convention |
| `ElmTerm` | `ciEnergized` | 1 = bus energised after the LF |
| `ElmLne` | `c:loading` | Loading [%] (= I/Inom; 30.08 % in the two-bus case, same as the analytic reference) |
| `ElmLne` | `m:I:bus1` | Current at end 1 [kA] |
| `ElmTr2` | `c:loading` | Loading [%] (read without errors on the 40 transformers of the test grid) |

They do not exist in 2026 SP3: `c:loadmax` (ElmLne), `m:Uline` (ElmTerm).

### Loads `ElmLod` (verified 2026-11-09 on the test grid)

| Attribute | Meaning |
|---|---|
| `plini`, `qlini` | P [MW] and Q [Mvar]. `qlini` always reflects the effective Q, whatever the input mode |
| `mode_inp` | Input mode: `DEF` = P and Q; `PC` = P and cos φ |
| `coslini` | cos φ |
| `pf_recap` | 0 = inductive, 1 = capacitive |
| `slini` | S [MVA] |

`plini`, `qlini`, `coslini` and `pf_recap` are stored **per operation
scenario**; `mode_inp` is grid data, common to all.

### Operation scenarios, SVS, generators and load flow (verified 2026-11-09)

| Class | Attribute / method | Notes |
|---|---|---|
| `Application` | `GetActiveScenario()`, `IsScenarioAttribute(cls, attr)` | 1 = the attribute is stored in the scenario |
| `IntScenario` | `Activate()` | Returns ≠ 0 if it is **already active**: check before calling |
| `IntScenario` | `Save()` | Without it, changes are lost when switching scenario |
| `ComLdf` | `iopt_lim` | 1 = respects reactive power limits (see `powerfactory_notes.md`) |
| `ComLdf` | `iopt_plim` | 1 = respects active power limits |
| `ElmSvs` | `qmax`, `qmin`, `nxcap`, `c:Qmax`, `c:Qmin`, `m:Q:bus1`, `usetp`, `i_ctrl` | `c:Qmax`/`c:Qmin` = range actually available. `m:Q:bus1` < 0 = **injects** reactive power (deduced from results, not checked in the documentation) |
| `ElmXnet` | `m:P:bus1` | < 0 = the external grid absorbs, i.e. there is export |
| `ElmXnet` | `m:Q:bus1`, `usetp` | `usetp` is a scenario attribute. Lowering it reduces the Q supplied by the external grid |
| `ElmTr2` | `c:nntap` | Tap position **computed** by the LF (`nntap` is the input one and does not change) |
| `ElmTr2` | `ntrcn`, `t2ldc`, `usetp`, `usp_low`, `usp_up` | Automatic tap control (scenario): enabled, controlled side (0 = HV, 1 = LV), setpoint and band |
| `TypTr2` | `itapch`, `tap_side`, `dutap`, `nntap0`, `ntpmn`, `ntpmx` | Type taps (common) |
| `TypTr2` | `strn`, `x1pu`, `r1pu`, `uktr`, `uktrr`, `pcutr`, `xtor` | In the test grid the impedance is given in p.u. (x1pu = 0.11, r1pu = 0.002). To resize, **change only `strn`**: PF recomputes `pcutr`. **Do not write `pcutr` by hand**: on 2026-11-09 it left `uktr`/`x1pu` at 0 and no LF converged |
| `ElmSym` | `q_min`, `q_max` (pu of Sn), `iqtype` | Q limits per scenario; `iqtype = 0` = use the element's own |
| `ElmSvs` | `qmax` = TCR Q (> 0), `qmin` = Q **per capacitor** (< 0), `nxcap` = number of capacitors | Capacitive capability = `nxcap` × \|`qmin`\| |
| `ElmGenstat` | `sgn`, `cosn`, `P_max`, `mode_inp`, `ngnum` | Common (not scenario). `P_max` = sgn·cosn. `iopt_plim` **does not exist** in `ElmGenstat` (2026-11-10): the P limit is the `ComLdf` option |
| `ElmGenstat` | `outserv`, `pgini`, `av_mode`, `qgini`, `cosgini`, `pf_recap`, `q_min`, `q_max`, `usetp` | Per scenario (`IsScenarioAttribute` = 1, 2026-11-10). cos φ = 1: `av_mode = constq`, `qgini = 0`, `cosgini = 1` |
| `ElmGenstat` | `q_min`, `q_max` (p.u. of `sgn`), `cQ_min`, `cQ_max` (Mvar = q·sgn), `Qmin_a`, `Qmax_a` (effective limits, Mvar), `pQlimType` (IntQlim, capability curve; `None` = fixed limits) | Verified 2026-11-10. With `av_mode = constv` and `iopt_lim = 1` the LF respects `q_min`/`q_max` (the RES stay at ±tan(acos 0.95)·P). `iqtype`, `iQlim` do not exist |
| `ElmGenstat` | `m:Q:bus1` [Mvar], `m:P:bus1` [MW] | LF results; **positive = delivered to the grid** (2026-12-20: a `constv` probe at 0.98 pu read +22.814 Mvar, the analytic injection 22.814). With `sgn` = 10000, `q_min`/`q_max` ±1 and P = 0, `c:Qmin`/`c:Qmax` and `Qmin_a`/`Qmax_a` = ±10000 Mvar and the bus holds `usetp` within 1e-6 pu |
| `IntScenario` | `GetProjectFolder("scen").AddCopy(scen, name)` | Creates a scenario that copies another one with all its data (2026-11-10) |
| `ElmSym` | `pgini` | PF stores 0 as 1e-10: compare with an absolute tolerance |
| `ElmSym` | `av_mode` (`constv`/`constq`), `ip_ctrl`, `pgini`, `qgini`, `usetp` | per scenario |
| `StaSwitch` | `on_off` | per scenario |

Does not exist: `ElmSym.i_mot` as a scenario attribute (returns 0 in
`IsScenarioAttribute`). `GetAvailableAttributesAsJson` fails if given `None`
arguments.

Writing with `SetAttribute` in engine mode: `mode_inp = "PC"`, `coslini` and
`pf_recap` are applied, `qlini` is recomputed immediately and the change
persists in the project. Checked by reading it again from another process.

### Contingency Analysis (verified 2026-11-10 on the two-bus case and the test grid)

| Class | Attribute / method | Notes |
|---|---|---|
| `ComNmink` | `iopt_cmd` | **1** = creates the contingencies as `ComOutage` inside the `ComSimoutage`. 0 and 2 create *fault cases* (`IntEvt` with `EvtShc`) in Library\Operational Library\Faults; 3 creates nothing |
| `ComNmink` | `iopt_lne`, `iopt_sym`, `iopt_trf`, `iopt_scap`, `iopt_sreac` | Classes that are tripped. `iopt_sym` includes `ElmGenstat` |
| `ComNmink` | `iopt_n1`, `iopt_n2`, `iopt_nc`, `optSel` (0 = whole system), `sel_user`, `cntNameDef` | `Execute()` returns 0. **It also generates out-of-service elements**: they must be filtered out. `GenerateContingenciesForAnalysis()` returns 1 and creates nothing; `GetAll()` fails |
| `ComOutage` | `Elms` | List of elements it trips (an attribute, not a method). Holds `None` if the element was deleted |
| `ComOutage` | `Execute()` | Computes **that** contingency and leaves the results in memory. **It also returns 0 when the LF does not converge** (2026-11-13: it leaves meaningless results, loadings of 641588 %); check convergence with `app.IsLdfValid()` (1 = valid, 0 = did not converge; matches the *Non Convergent Cases* of the native analysis). It does not modify the grid: the tripped element keeps `outserv = 0`, but has no `c:loading`. A later `ComLdf` returns the base case |
| `ComOutage` | `SetObjs(list)`, `number`, `outserv` (= "Not analysed") | `sim.CreateObject("ComOutage", name)` + `SetObjs` creates a custom contingency |
| `ComSimoutage` | `Execute()`, `p_rescnt` (ElmRes), `loadmax`, `vlmin`, `vlmax` | **Recording** limits of the ElmRes (80 %, 0.95 and 1.05 by default). `AddCntcy` expects a `ComOutage`, not an element. `nrProcessedCnt`, `nrCntIslanding`… cannot be read |
| `ElmRes` (contingencies) | `Load()`, `GetNumberOfRows()`, `FindColumn(obj, var)`, `FindColumn("b:number")`, `GetValue(row, col)[1]` | One row per contingency; `b:number` = `ComOutage.number`. Whatever does not exceed the recording limits is 1e35 |
| `ElmTerm` | `b:ipat` | Island index after the calculation |

**Islands with generation only:** if a contingency leaves a generator alone on
its bus (outage of a single step-up transformer), PF keeps that island
energised with the generator at its P setpoint and solves the main grid **as
if its power were still arriving** (the interconnection flow does not change).
The native analysis does not detect it either. With the transformer really out
of service, or tripping transformer and generator together, the main grid does
lose that generation. That is why `analysis/n1` recomputes those contingencies
tripping the generator too.

In a normal `ComLdf`, an island with generation only shows `ciEnergized = 1`
and `m:u = 0`.

In the test grid, with some setpoints the native analysis did **not
converge** in 7 of those contingencies ("could not be analysed"). Adopted
solution: the step-up contingency also trips its generator
(`ComOutage.SetObjs([trafo, gen])`); then all of them converge.

`ComCntreport` ("Contingency Analysis Tabular Reports", in the study case):
filters `iopt_maxl` (loading threshold, 80 %), `iopt_vmin`/`iopt_vmax`
(0.95/1.05); reports `iopt_ml` (worst loadings), `iopt_lv`,
`iopt_vcl`/`iopt_vcv` (violations per case), `iopt_mml`/`iopt_mmu`
(min./max. voltage), `iopt_nc` (non-convergent cases); `p_rescnt` = ElmRes of
the analysis. Read 2026-11-10.

Read without errors on the test grid for the component tables (2026-11-10):
`TypLne.rline`, `xline`, `bline`, `uline`, `sline`; `TypTr2.uktr`, `pcutr`,
`dutap`, `ntpmn`, `ntpmx`; `TypSym.sgn`, `cosn`, `ugn`; `ElmSym.av_mode`,
`q_min`, `q_max`, `ngnum`; `ElmXnet.bustp`, `snss`; `ElmSvs.i_ctrl`.

`ComCntreport.iopt_mde`: 0 = report as text in the output window (works in
engine mode and is read with `GetOutputWindow().GetContent()`); 1 = table
window (GUI only; in engine mode it writes nothing); 2 is not valid. Verified
2026-11-10.

`app.GetOutputWindow()` works in engine mode: `Clear()` and `GetContent()`
(list of lines of the output window, e.g. the Contingency Analysis log).
Verified 2026-11-10.

### Export to pandapower (verified 2026-11-10 on the test grid, 7 scenarios)

`pfauto.export.pandapower_net` reproduces the PF load flow without differences
(losses, U, loadings and exchange with the external grid) in the 7 scenarios.
Read with a value:

| Class | Attributes | Notes |
|---|---|---|
| `TypLne` | `cline` [µF/km], `gline`, `frnom` | `cline` = `bline`/(2π f) |
| `ElmLne` | `fline` | Ampacity derating factor (1.0) |
| `TypTr2` | `nt2ag`, `vecgrp`, `tr2cn_h`, `tr2cn_l`, `tap_side`, `nntap0`, `pfe`, `curmg`, `phitr`, `uk0tr` | `nt2ag` × 30° = phase shift (YNd1 → 30°). `tap_side` 0 = HV |
| `ElmTr2` | `c:nntap` | Tap computed by the LF (may differ from `nntap`) |
| `ElmSym` | `c:Qmin`, `c:Qmax` [Mvar] | = `q_min`·Sn·ngnum (`q_min`/`q_max` of the element in pu; those of the type are ±1) |
| `ElmGenstat` | `c:Qmin`, `c:Qmax`, `q_min`, `q_max` (pu of `sgn`), `ddroop`, `mode_inp` | `c:` only when in service |
| `ElmSvs` | `c:Qmin`, `c:Qmax` | Depend on U²: 50·u² Mvar for a 50 Mvar SVS |
| `ElmXnet` | `cQ_min`, `cQ_max` (±9999), `uset_mode` | No Q limits of its own |
| `ElmNet` | `c:LossP`, `c:LossQ`, `c:GenP`, `c:LoadP` | Total losses after the LF (in `Grid` and `Summary Grid`) |
| `ComLdf` | `iopt_plim` (1), `iopt_at` (1) | P limits active and automatic taps |
| `StaSwitch` | `on_off` | Cubicle switch (1 = closed). Per scenario: in one scenario of the test grid 5 were open at a generation site. They must be read in addition to `outserv` |
| `StaCubic` | `obj_id`, `cterm`; `sw.GetParent()` = cubicle | Element and bus of the switch |

### Input parameters used to build the two-bus case (verified 2026-11-09)

| Class | Attributes |
|---|---|
| `ElmNet` | `frnom` |
| `ElmTerm` | `uknom`, `iUsage` |
| `TypLne` | `uline`, `sline`, `nlnph`, `nneutral`, `rline`, `xline`, `cline`, `bline` |
| `ElmLne` | `typ_id`, `dline`, `bus1`, `bus2` |
| `ElmXnet` | `bus1`, `bustp`, `usetp`, `phiini`, `snss` |
| `ElmLod` | `bus1`, `plini`, `qlini` |
| `ComLdf` | `iopt_net` |

### Export to JSON (verified 2026-11-09 with the two-bus case)

They returned a value (not `None`) when exporting the two-bus project:

`GPSlat`, `GPSlon` and `outserv` (ElmTerm); `nlnum` and `outserv` (ElmLne);
`cohl_` (TypLne); `cterm` (StaCubic); `outserv` (ElmLod, ElmXnet).

### Quasi-dynamic simulation (`ComStatsim`), verified 2026-11-18

The licence used includes Quasi-Dynamic Simulation, OPF and short circuit
(`pfauto explore-commands` checks yours). `GetAttributes()` fails on these
objects; names are found with `HasAttribute` + `GetAttributeDescription`.

| Class | Attribute / method | Notes |
|---|---|---|
| `ComStatsim` | `calcPeriod` | 0 = one day, 1 = one month, 2 = one year (of 1970, ignoring `startTime`), **4 = user period**; 5 is not valid |
| `ComStatsim` | `startTime`, `endTime` | Seconds since 1970 in UTC; `endTime` is **not included** (00:00-23:00 -> 23 instants) |
| `ComStatsim` | `stepSize`, `stepUnit` | `stepUnit`: 0 s, 1 min, **2 h**, 3 days... |
| `ComStatsim` | `results` (ElmRes), `iopt_net` | `results` is `None` until the first run. It uses the options of the study case `ComLdf` (with `iopt_lim = 1` it gives the same as a manual LF at a single instant) |
| `ElmRes` (QDS) | `AddVariable(obj, var)` (0 = ok), `GetNumberOfColumns`, `GetObject(c)`, `GetVariable(c)`, `GetValue(r, -1)` = time | By default: `b:number`, `b:noconv`, `c:umin`/`c:umax`/`c:Maxloading`/`c:LoadP` of each ElmNet, `m:u` of the buses, `c:loading` of the branches, `m:P:bus1` of generators and external grid. **The grid's `c:Maxloading` is not the maximum loading of lines and transformers** (85.4 % with lines and transformers at 71.5 %): use the `c:loading` of each branch |
| `IntCase` | `iStudyTime` | Seconds since 1970. QDS leaves it at the last instant: restore it |
| `ChaTime` | `source` (0 = table), `usage` (0 = %, 1 = relative, **2 = absolute**), `repeat` (0 daily, 1 weekly, 2 monthly, **3 yearly**), `cunit` (with `repeat = 3`: **0 = hours**, 1 days, 2 weeks, 3 months), `stepSize`, `vector`, `approx`, `iopt_stamp`, `f_name` | PF fixes the length of `vector` (yearly hourly: 8784) and `SetAttribute("vector", list)` **only accepts that length** |
| `ChaRef` | `typ_id` | Inside the element, named after the parameter (`plini`, `pgini`) |

- **Hour of the year:** PF evaluates the ChaTime in fixed local time UTC+1,
  without daylight saving: at UTC instant t it uses
  `vector[hour_of_year_UTC(t) + 1]`, with a real 365-day year. Checked in
  January, at the March clock change, in July and on 31 December.
- Relative `plini` on `PC` loads: Q follows the cos phi. Absolute `pgini` on
  `ElmSym` and `ElmGenstat`: correct.
- **A ChaTime on `outserv` has no effect** (the out-of-service unit stays out).
- A ChaTime on `usetp` works on `ElmSym` (constv), `ElmXnet` and `ElmSvs`. On
  `qgini` of a constq `ElmSym` with `mode_inp = "PC"` (and P = 0) it **has no
  effect** (nor on `sgini` or `cosgini`); with `mode_inp = "PQ"` it does.
- Single instants: QDS = manual LF (differences < 0.05 MW / 0.05 Mvar). On
  consecutive days, QDS **carries the state of the previous hour**
  (`ComLdf.iopt_noinit = 0` in a normal LF): from the 2nd hour on, the
  interconnection Q differs by tens of Mvar in normal hours and much more near
  voltage collapse.

### Optimal power flow (`ComOpf`), 2026-11-18

| Class | Attribute | Notes |
|---|---|---|
| `ComOpf` | `iopt_obj` (`"los"` = minimum losses), `iopt_ACDC` (0 = AC), `iopt_pd`/`iopt_qd` (generator P/Q controls), `iopt_trf` (taps), `iopt_sht` (shunts), `iopt_brnch`/`iopt_bus`/`iopt_genP`/`iopt_genQ` (constraints), `iopt_add` (boundary flows), `iInit`, `solver` (0 standard, 1 Ipopt), `iopt_show` | In the test grid: `los`, generator P and Q, all constraints except boundary, no taps. `Execute()` = 1 if there is no solution ("Interior point algorithm failed") |
| `ComOpf` | `iopt_ACDC` (2026-11-29) | **0 = AC** (interior point; "Interior point algorithm converged"), 1 = DC (mixed-integer linear program, solver Cbc). Integer flags `iopt_pd`, `iopt_qd` ("Generator/SVS reactive power dispatch"), `iopt_trf`, `iopt_sht`, `iopt_genP`, `iopt_genQ` ("...of generators/SVS"), `iopt_brnch`, `iopt_bus`, `iopt_add`: 1 = on. `calculations.opf.LOSS_OPTIONS` sets them (AC, `los`, P and Q controls, no taps or shunts, all constraints except boundary); `run_opf` converged with them on the test grid (code 0, nothing written to the model) |
| `ElmSym`, `ElmGenstat`, `ElmXnet` | `ictpg`, `ictqg` (the OPF controls P / Q), `Pmin_uc`/`Pmax_uc` + `iOPFCPmin`/`iOPFCPmax` (operating P limits), `iOPFCQmin`/`iOPFCQmax` | All 0 by default. Q limits: `q_min`/`q_max` (pu) on `ElmSym`/`ElmGenstat`; on `ElmXnet` they are **`cQ_min`/`cQ_max` (Mvar)** (its `q_min`/`q_max` are something else, 0/100) |
| `ElmSym` | `costp` | Cost per MW (0) |
| `ElmLne`, `ElmTr2` | `maxload` | Maximum loading for the OPF (%, 100 by default) |
| `ElmTerm` | `vmin`, `vmax` | OPF voltage limits (0 / 1.05 by default) |
| `ElmSvs` | `iOPFCQmin`/`iOPFCQmax` | **With them at 1 the OPF never converges** (warnings "Repeated reactive power limitation... Q orientation"): leave them at 0 |

### Short circuit (`ComShc`), 2026-11-18

Results on `ElmTerm`: `m:Ikss` (kA), `m:Skss` (MVA), `m:ip`, `m:Ib`, `m:Sb`,
`m:Ith`, `m:R`, `m:X` (ohm). With `calculations.short_circuit.IEC_MAX_OPTIONS`
on the two-bus case (c = 1.1; R/X of the external grid 0.1): Ik'' = 26.24 kA
(bus 1) and 3.004 kA (bus 2), the same as `reference.analytic.ik_two_bus`.
A bus has `HasAttribute("m:Ikss") == 0` when the method gives no Ik'' (ANSI).

Command options (2026-11-29; found with `HasAttribute` +
`GetAttributeDescription`, encodings from the method line of the ASCII
report, `iopt_asc = 1`, and from the results):

| Attribute | Values |
|---|---|
| `iopt_mde` (Method) | 0 = VDE 0102 Part 0 / DIN EN 60909-0, **1 = IEC 60909**, 2 = ANSI (no `m:Ikss`), 3 = complete (pre-fault LF), 4 = IEC 61363 (pre-fault LF), 5 = IEC 61660 (DC), 6 = ANSI/IEEE 946 (DC), 7 = VDE 0102 Part 10 (DC). **A new study case uses 0 (VDE)**, and so did the test grid; 0 and 1 give the same Ik'' in both |
| `iopt_shc` (Fault Type) | String: **`"3psc"`** three-phase, **`"2psc"`** two-phase, **`"spgf"`** single-phase to ground, **`"2pgf"`** two-phase to ground (2026-12-07). Any other string is stored and runs **without error as three-phase** (see below) |
| `iopt_cur` (Calculate) | **0 = maximum**, 1 = minimum short-circuit currents (the minimum uses `ElmXnet.snssmin`/`rntxnmin` and c_min) |
| `iopt_allbus` (Fault location) | 0 = user selection (`shcobj`; fails without one: "Please select valid fault locations"), **1 = busbars and junction nodes**, 2 = all busbars (the default). 1 and 2 gave results on the same buses in the two-bus case (also with a junction node) and in the test grid (49 busbars) |
| `cfac`, `iopt_cdef` | Voltage factor c (1.1) and how it is defined (0 = standard table) |
| `iec_pub` | IEC 60909 edition (`2016`; description "Published:2016:2001") |
| `iopt_asc` | 1 = writes the ASCII report to the output window |

`calculations.short_circuit.IEC_MAX_OPTIONS` = `iopt_mde` 1, `iopt_shc`
"3psc", `iopt_cur` 0, `iopt_allbus` 1.

#### Fault types, minimum currents and converter contribution (verified 2026-12-07)

Checked on the two-bus validation project rebuilt with `models.two_bus.build`
(110 kV, line 5 + j20 Ω; zero sequence added by hand) and read-only on the
test grid (49 busbars, one `ElmXnet`, eight `ElmGenstat`). Names found in
`datascheme.db` and confirmed with `HasAttribute` + `GetAttributeDescription`.

**Fault type strings.** The four valid values run with `iopt_mde` = 1 (IEC
60909) and 0 (VDE), maximum and minimum (`iopt_cur` 0 and 1), `Execute()` = 0.
The ASCII report (`iopt_asc` = 1) names them "3-Phase Short-Circuit",
"2-Phase Short-Circuit", "Single Phase to Ground", "2-Phase to Ground". A
wrong string (`"1psc"`, `"1pgf"`, `"xxxx"`) is accepted by `SetAttribute`,
read back unchanged, and the calculation runs **as three-phase without a
warning** (the report shows the raw string). Prefixes are worse: `"sp"` and
`"2p"` make the report say "Single Phase to Ground" / "2-Phase Short-Circuit"
while the results are still three-phase. Only use the four exact strings.

**Results on `ElmTerm` for unbalanced faults.** The faulted phases for PF
are A (single-phase) and B, C (two-phase):

| Attribute | Meaning |
|---|---|
| `m:Ikss` (kA) | Ik'' of **phase A**. Single-phase: the fault current (= `m:Ikss:A` = `m:I0x3`). **Two-phase and two-phase-to-ground: 0** (phase A is healthy) |
| `m:Ikss:A`, `m:Ikss:B`, `m:Ikss:C` | Ik'' per phase. Two-phase faults: use `m:Ikss:B` / `m:Ikss:C` (equal for `2psc`; slightly different for `2pgf`) |
| `m:Skss`, `m:Skss:A/B/C` (MVA) | **Per-phase power for unbalanced faults: Un · Ik'' / √3**, not √3 · Un · Ik'' (single-phase at bus 1: 1666.7 MVA = 5000 / 3 with Ik'' = Ik3''). For `3psc` it is √3 · Un · Ik'' |
| `m:ip`, `m:ip:A/B/C`, `m:Ib`, `m:Ib:A/B/C`, `m:Ith`, `m:Ith:A` | Same pattern as `m:Ikss`: without a suffix they are phase A (0 for two-phase faults) |
| `m:I0x3` | 3·I0 (earth current); 0 for `2psc`. Only exists after an unbalanced fault |
| `m:I0`, `m:I1`, `m:I2` | Sequence currents (kA). Only after an unbalanced fault |
| `m:R0`, `m:X0`, `m:R1`, `m:X1`, `m:R2`, `m:X2`, `m:Z0`, `m:Z1`, `m:Z2` (Ω) | Sequence impedances at the fault location; only after an unbalanced fault (`m:R`, `m:X` always) |
| `m:u`, `m:u:A/B/C` (pu), `m:U:A/B/C` (kV) | Voltages at the fault location during the fault |

**Zero-sequence data used** (all on the live objects; "max"/"min" = the
maximum/minimum short-circuit case):

| Class | Attribute | Notes |
|---|---|---|
| `ElmXnet` | `snss`, `rntxn`, `cmax` | Sk''max [MVA], R/X max, c max (1.1) |
| `ElmXnet` | `snssmin`, `rntxnmin`, `cmin`, `xntrnmin` | Sk''min [MVA], R/X min, c min (1.0), X/R min. **Default `snssmin` = 8000 MVA, larger than the default `snss` = 5000**: set it when creating an external grid |
| `ElmXnet` | `x0tx1`, `r0tx0`, `x0tx1min`, `r0tx0min` | X0/X1 and R0/X0, max and min (defaults 1.0 and 0.1) |
| `ElmXnet` | `z2tz1`, `z2tz1min`, `C0` | Z2/Z1 (1.0) and C0 [µF] |
| `TypLne` | `rline0`, `xline0` [Ω/km] | Zero-sequence R0', X0' (default **0**: a single-phase fault then sees no line zero-sequence impedance). Also `cline0` [µF/km], `bline0` [µS/km] |
| `ComShc` | `cfac_min` | 0.95 ("Equivalent voltage source factor"); with `iopt_cdef` = 0 the minimum run used c = 1.0 at 110 kV, not this value |

**Two-bus check (IEC 60909, max).** Grid Sk'' = 5000 MVA, R/X = 0.1,
X0/X1 = 1, R0/X0 = 0.1; line Z1 = 5 + j20 Ω, Z0 = 15 + j60 Ω. Textbook
values: Ik3'' = c·Un / (√3·|Z1|), Ik2'' = c·Un / |2·Z1|, Ik1'' = √3·c·Un / |2·Z1 + Z0|.

| Bus | Ik3'' PF / formula [kA] | Ik2'' PF (`m:Ikss:B`) / formula | Ik1'' PF (`m:Ikss`) / formula |
|---|---|---|---|
| Bus 1 | 26.2432 / 26.2432 | 22.7273 / 22.7273 | 26.2432 / 26.2432 |
| Bus 2 | 3.0044 / 3.0044 | 2.6019 / 2.6019 | 1.8883 / 1.8883 |

Single-phase at bus 2: `m:I0` = `m:I1` = `m:I2` = 0.6294 kA, `m:Skss` =
119.93 MVA (= 110 · 1.8883 / √3), `m:ip` = 4.027 kA.

**Minimum currents (`iopt_cur` = 1)** use `snssmin`, `rntxnmin`, c = 1.0 and
the **line resistance at 80 °C** (R × 1.24). Two-bus with `snssmin` = 2500
MVA: Ik3'' = 13.1216 kA at bus 1 (formula 13.1216) and 2.4712 kA at bus 2;
with the line R × 1.24 the formula gives 2.4712 (2.4989 with R at 20 °C).
Single-phase minimum at bus 2: 1.6016 kA (formula with R1, R0 × 1.24:
1.6016). On the test grid (`snss` 10000 / `snssmin` 8000 MVA) the minimum is
lower at all 49 busbars, typically 9-10 %. On the 20 kV generator buses
behind the delta winding of a YNd transformer the single-phase Ik'' is 0
only when the generator there is out of service (no zero-sequence path);
with it in service (`TypSym.x0sy` 0.1 pu) Ik1'' is 3-14 % above Ik3''.

**Contribution of `ElmGenstat` (converters).** With IEC 60909 and VDE
(`iopt_mde` 1 and 0) a static generator contributes **only what is entered
as a current source**, added to Ik'' of the fault:

| Attribute (`ElmGenstat`) | Effect (two-bus, generator of 100 MVA at bus 2) |
|---|---|
| `Ikss3PF` [kA] | "Initial symmetrical short-circuit current contribution: Three-phase faults". Added to Ik''3 of the **maximum** run: 3.0044 → 3.5044 kA with 0.5; `m:ip` + √2 · 0.5. **Default 0 = no contribution** |
| `Ikss1PF`, `Ikss2PF` [kA] | Same for single-phase (`spgf`: 3.0044 → 3.3044 with 0.3) and two-phase faults (`2psc`, `m:Ikss:B`: 2.6019 → 2.9483 with 0.4) |
| `IkPFmax` [kA] | Steady-state contribution: changes `m:Ik` and `m:Ib` (3.0044 → 3.6044 with 0.6), not `m:Ikss` |
| `IkPFmin`, `IkWDmax`, `IkWDmin` [kA] | No effect seen on the minimum run (`iopt_cur` = 1 ignores all of the above) |
| `iShcModel` | "Short-Circuit Model": 0 equivalent synchronous machine, 1 dynamic voltage support, 2 doubly fed asynchronous generator, 3 full size converter. **No effect with IEC/VDE**; used by the complete method (`iopt_mde` = 3: 3.27 kA with 3 vs 2.74 kA with 0) |
| `Kfactor` (2.0), `Ikss` [kA] ("Max. Fault Contribution: Subtransient Short-Circuit Current"), `iNoShcContr`, `ip_ctrl`, `ip_mode`, `shcDeadband`, `r2shc`/`x2shc` (99999 pu), `R0toR1`/`X0toX1` | No effect with IEC/VDE in the cases tried; `Ikss` does change the complete method (3.24 kA with 0.5) |
| `Inom` [kA] | Rated current (= `sgn` / (√3 · Un)) |

Not found on `ElmGenstat`: `iSkss`, `kfactor`, `IthreshSHC`, `iShcProt`.

On the test grid all eight `ElmGenstat` have `Ikss3PF` = `Ikss1PF` =
`Ikss2PF` = 0, so they add nothing: putting them all out of service
(temporarily, restored, scenario not saved) left Sk'' unchanged at every
busbar. They connect directly to HV busbars (no step-up `ElmTr2`).

### SVS, shunts, three-winding transformers and series elements (verified 2026-12-07)

Checked on a scratch project (132 kV slack and line, PC load, SVS, two
shunts, ElmTr3 132/33/11 kV, series reactor and series capacitor; LF with
`iopt_lim = 1`, converged), removed for good afterwards. `GetAttributes()`
and `GetAvailableAttributesAsJson` do not exist or fail on elements
(`DataObject`); the candidate names came from the attribute table of the
data scheme shipped with PowerFactory (`datascheme.db`, SQLite, tables
`Class` and `Attribute`; it lists stored attributes, not `c:`/`m:` results)
and each one was confirmed on the live object with `HasAttribute`,
`GetAttributeDescription`, `GetAttributeUnit` and a value. "Scen." = 1 if
`IsScenarioAttribute` = 1.

| Class | Attribute | Scen. | Notes |
|---|---|---|---|
| `ElmSvs` | `qsetp` | 1 | "Q Setpoint" [Mvar]. Read and write; the LF does not change it. Used only with `i_ctrl = 2`: then `m:Q:bus1` = `qsetp` (same sign: −5 = injects 5 Mvar) |
| `ElmSvs` | `i_ctrl` | 1 | Control mode: **0 = fixed** (Q from the actual values `nncap` × `qmin` + `tcrqact`, scaled with u²), **1 = voltage control** (`usetp`), **2 = reactive power control** (`qsetp`); 3 and above are refused by `SetAttribute` |
| `ElmSvs` | `nncap`, `tcrqact` | 1 | Actual number of capacitors and actual TCR Q (used with `i_ctrl = 0`) |
| `ElmSvs` | `tcrmax` | 0 | "TCR: Max. limit" [Mvar]. With 0 the LF warns "TCR: Maximum reactive power limit exceeded (... > Qmax = 0)" and `c:Qmin` stays 0 even with `qmax` > 0 |
| `ElmLod` | `plini` (`mode_inp = "PC"`) | 1 | `SetAttribute("plini", p)` recomputes `qlini` **immediately** (= p · tan(acos `coslini`)); the LF gives the same Q. Inside an active operation scenario it is the same, and after `Save()` the scenario keeps its value while the base data keep theirs (checked by deactivating and re-activating the scenario) |
| `ElmShnt` | `bus1`, `outserv` | 0 / 1 | What `export.grid_json` reads: correct names (the exported JSON had the bus and the state of both shunts) |
| `ElmShnt` | `shtype` | 0 | Shunt type: **1 = R-L (reactor, uses `qrean`)**, **2 = C (capacitor, uses `qcapn`)**, 0 = R-L-C (uses `qtotn`); 3 and 4 accepted, not identified; 5 refused. **Set `shtype` before the ratings**: changing it recomputes them (a `qcapn` written before `shtype = 2` was reset to 0) |
| `ElmShnt` | `ushnm` | 0 | Rated voltage [kV]. Default 6 kV: on a 132 kV bus the LF stops with "Nominal voltage differs by −95.45 % from bus voltage" |
| `ElmShnt` | `qcapn`, `qrean`, `qtotn` | 0 | Rated Q **per step** [Mvar]: C, L, L-C. Also `bcap` (µS), `ccap` (µF), `xrea` (Ω), `rlrea` (mH), derived |
| `ElmShnt` | `ncapx`, `ncapa` | 0 / 1 | Max. steps (grid data) and actual steps (scenario). Q = steps × Q per step: `ncapa` 1 → −10 Mvar, 2 → −20 Mvar with `qcapn = 10` |
| `ElmShnt` | `m:Q:bus1`, `m:P:bus1`, `m:I:bus1` | — | LF results. **`m:Q:bus1` < 0 = capacitor** (injects), > 0 = reactor. There is no `c:loading` |
| `ElmShnt` | `mode_inp`, `iswitch`, `imldc`, `usetp_mx`/`usetp_mn` | 0 / 1 / 1 / 1 | Input mode (`DEF`), switchable, control mode (`V`), voltage band of the controller |
| `ElmTr3` | `typ_id`, `bushv`, `busmv`, `buslv` | 0 | Type and the three cubicles (HV, MV, LV) |
| `ElmTr3` | `nt3nm` | 0 | Parallel transformers |
| `ElmTr3` | `n3tap_h`, `n3tap_m`, `n3tap_l` | 1 | Tap position per winding (input) |
| `ElmTr3` | `outserv`, `ntrcn`, `ictrlside`, `t3ldc`, `usetp`, `usp_up`, `usp_low` | 1 | Out of service and automatic tap control (side with the tap, controlled node, setpoint, band) |
| `ElmTr3` | `maxload` | 0 | Max. loading [%] |
| `ElmTr3` | `m:P:bushv`, `m:Q:bushv`, `m:P:busmv`, `m:Q:busmv`, `m:P:buslv`, `m:Q:buslv`, `m:I:bushv`/`busmv`/`buslv` | — | LF results; same sign convention as `ElmTr2` (positive out of the bus into the transformer) |
| `ElmTr3` | `c:loading`, `c:loading_h`, `c:loading_m`, `c:loading_l` | — | `c:loading` = the largest of the three windings (17.1 % = `c:loading_m`) |
| `ElmTr3` | `c:n3tap_h`, `c:Ploss`, `c:Qloss` | — | Tap computed by the LF (HV) and losses [MW, Mvar] (`c:Ploss` = sum of the three `m:P`). `c:nt3tap_h` and `c:nntap_h` do not exist |
| `TypTr3` | `strn3_h`, `strn3_m`, `strn3_l`, `utrn3_h`, `utrn3_m`, `utrn3_l` | 0 | Rated MVA and kV per winding |
| `TypTr3` | `uktr3_h`, `uktr3_m`, `uktr3_l`, `pcut3_h`, `pcut3_m`, `pcut3_l` | 0 | uk [%] and copper losses [kW] per pair: **`_h` = HV-MV, `_m` = MV-LV, `_l` = LV-HV** |
| `TypTr3` | `tr3cn_h`/`_m`/`_l`, `nt3ag_m`, `nt3ag_l`, `n3tmn_h`, `n3tmx_h`, `du3tp_h` | 0 | Vector groups, phase shifts, tap range and voltage per tap (also `_m`, `_l`) |
| `ElmSind` | `bus1`, `bus2`, `outserv` | 0 / 0 / 1 | Series reactor: terminals i and j |
| `ElmSind` | `ucn` [kV], `Curn` [kA], `xrea` [Ω], `rrea` [Ω] | 0 | Ratings and impedance. `Sn` (= √3·ucn·Curn), `lrea` (mH) and `uk` (%) are derived from them |
| `ElmScap` | `bus1`, `bus2`, `outserv`, `ibypassed` | 0 / 0 / 1 / 1 | Series capacitor; `ibypassed` = bypassed (scenario) |
| `ElmScap` | `ucn` [kV], `Curn` [kA], `xcap` [Ω] | 0 | Ratings and reactance. `bcap` (S, = 1/`xcap`), `ccap` (F) and `Sn` are derived |
| `ElmSind`, `ElmScap` | `m:P:bus1`, `m:Q:bus1`, `m:P:bus2`, `m:Q:bus2`, `m:I:bus1`, `m:I:bus2`, `c:loading`, `c:Ploss`, `c:Qloss` | — | LF results. `c:loading` = I/`Curn` (8.91 % = 0.04455/0.5 kA). `c:Qloss` < 0 on the capacitor |

`ElmSvs` results `m:u` and `m:u1` do not exist (read the bus).

### RMS simulation (`ComInc` / `ComSim`), verified 2026-12-07

Checked on a script-built case (slack `ElmXnet`, three 132 kV buses, one
`ElmSym` with a default `TypSym` and no controllers, a load) and on the test
grid (49 buses, 9 `ElmSym` in service, no `ElmComp`/`ElmDsl`, one
`ElmXnet` with the default inertia).

| Class | Attribute | Notes |
|---|---|---|
| `ComInc` | `iopt_sim` | `"rms"` (default); EMT is another value, not tried |
| `ComInc` | `iopt_net` | `"sym"` = balanced network (default) |
| `ComInc` | `dtgrd` [s], `tstart` [s] | Integration step (default 0.01) and start time (default −0.1) |
| `ComInc` | `dtout` [s], `mult_out` | Output step = `mult_out` · `dtgrd` (default 2). PF rewrites `dtout` when the simulation runs |
| `ComInc` | `p_resvar` | Result object (`ElmRes`); **`None` in a new study case** |
| `ComInc` | `p_event` | Events folder (`IntEvt`); `None` = the study case's `IntEvt` "Simulation Events/Fault". Another `IntEvt` created in the study case and set here is used instead |
| `ComInc` | `iopt_outofstep`, `outofstepdet` [deg] | Out-of-step detection on (1, default) and detection angle (360) |
| `ComInc` | `iopt_dfrotx` | 1 = compute `c:dfrotx` (maximum rotor angle deviation); 0 (default) leaves it at 0 |
| `ComInc` | `p_simscn` | Set by `Execute()`, see `IntScn` below |
| `ComSim` | `tstop` [s] | Absolute stop time (default 0); `dtstop` = relative |
| `IntEvt` | — | `app.GetFromStudyCase("IntEvt")` returns the existing "Simulation Events/Fault"; events are its children (`CreateObject`) |
| `EvtShc` | `p_target`, `time` [s], `i_shc` | Fault on a bus (`ElmTerm`) or a line (`ElmLne`, with `shcLocation` [%] from bus 1, default 50). `i_shc` 0 = three-phase, **4 = clear the fault** (verified with the output window). Other `i_shc` values are accepted and read back unchanged: not verified |
| `EvtShc` | `R_f`, `X_f` [Ω] | Fault impedance (default 0) |
| `EvtSwitch` | `p_target`, `time`, `i_switch` | `i_switch` 0 = open. On an element (`ElmLne`, `ElmSym`) it opens the breakers (`StaSwitch`) of all its cubicles. Without a `StaSwitch` in the cubicle the event does nothing (see notes) |
| `EvtOutage` | `p_target`, `time`, `i_what` | `i_what` 0 = take out of service ("Element set to out of service"); works without breakers |
| `EvtGen`, `EvtParam` | `p_target`, `time`, `dP`/`dQ` [MW/Mvar]; `variable`/`value` | Exist; not run |
| `ElmRes` | `AddVariable(obj, "var")` | Returns 0, also for a variable that will not exist |
| `ElmRes` | `Load()`, `GetNumberOfRows()`, `GetNumberOfColumns()`, `FindColumn(obj, "var")`, `GetValue(row, col)`, `Release()` | Work in engine mode. `GetValue` returns `[0, value]`; `col` = −1 is time [s]. `FindColumn` = −1 for a variable that does not exist |
| `IntScn` | — | **`ComInc.Execute()` creates `IntScn` "Simulation Scan" in the study case** and sets `p_simscn` to it |
| `TypSym` | `tag` [s], `iner_inp`, `model_inp` | Acceleration time constant Tag = 2H, rated to Pgn (default 10 s, i.e. H = 5 s); `model_inp` "det" (default) |
| `TypSym` | `xd`, `xq`, `xds`, `xqs`, `xdss`, `xqss`, `xl`, `rstr` [pu]; `tds0`, `tqs0`, `tdss0`, `tqss0` [s] | Defaults 2.0 / 2.0 / 0.3 / 0.3 / 0.2 / 0.2 / 0.172 / 0; 6.67 / 6.67 / 0.075 / 0.075 |
| `ElmSym` | `iv_mode` | 1 = voltage control in the load flow (PV, `usetp`); 0 (default) = constant Q. Without an AVR model the excitation stays constant in RMS (`s:ve`) |
| `ElmXnet` | `tag` [s] | Acceleration time constant: **default 999999 = infinite inertia** (the frequency does not move) |
| `ElmXnet` | `K` [MW/Hz], `Kpf` [MW/Hz] | "Secondary" and "Primary frequency bias". In RMS, `K` = 500 gave a droop response; `Kpf` = 500 alone changed nothing |

**Signals** (after `ComSim`, read from the `ElmRes`):

| Object | Variable | Notes |
|---|---|---|
| `ElmSym` | `s:firel` (= `c:firel`) [deg] | Rotor angle relative to the reference machine (the slack `ElmXnet`); wraps to (−180, 180] |
| `ElmSym` | `s:firot` [deg] | Rotor angle (about 3° below `s:firel` in the cases tried) |
| `ElmSym` | `s:xspeed` (= `s:speed`) [pu] | Speed |
| `ElmSym` | `s:outofstep` (= `c:outofstep`) | 0, then 1 from the pole slip onwards (stays 1) |
| `ElmSym` | `s:pt`, `s:xme`, `s:xmt`, `s:pgt` [pu] | Turbine power (constant without a governor) and electrical torque |
| `ElmSym` | `s:ve`, `s:ut` [pu]; `m:P:bus1`, `m:Q:bus1` | Excitation and terminal voltage; power |
| `ElmSym` | `c:dfrotx` [deg] | Only with `ComInc.iopt_dfrotx` = 1 |
| `ElmTerm` | `m:u`, `m:u1` [pu], `m:phiu` [deg], `m:fehz` [Hz], `m:fe` [pu] | Bus voltage and electrical frequency |
| `ElmXnet` | `m:P:bus1`, `s:xspeed`, `s:speed` | `s:xspeed` stays 1 with the default `tag` |

Not available (`FindColumn` −1): `m:dfehzdt` on a bus (compute RoCoF from
`m:fehz`) and `m:fehz` on an `ElmXnet`.

**Runs.** One machine (500 MVA, 350 MW, H = 5 s) behind 20 km of line, two
parallel 40 km lines to the slack:

- Three-phase bus fault next to the machine, cleared (`i_shc` 4) after
  100 ms: `s:firel` from 67.2° to a maximum of 90.3° at 0.34 s, then damped
  swings; `s:outofstep` 0. After 500 ms: the angle passes 180° at 0.43 s,
  pole slip in the output window at 0.742 s, `s:outofstep` 1, speed 1.30 pu
  at 5 s (no governor). Critical clearing time by bisection: 0.264 s
  stable, 0.266 s unstable.
- Fault in the middle of one parallel line, cleared after 100 ms by opening
  the line (`EvtSwitch` on the `ElmLne`, or `EvtOutage`: identical results):
  stable, new angle about 79°.
- Second machine (150 MW) tripped with `EvtOutage`. With the default
  `ElmXnet` `tag` the frequency stays within ±0.025 Hz. With `tag` = 10 s and
  `K` = 500 MW/Hz: lowest point 49.739 Hz at 2.46 s, 49.750 Hz at 20 s, mean
  RoCoF −0.355 Hz/s over the first 0.5 s. With `tag` = 10 s and `K` = 0 the
  frequency falls at −0.575 Hz/s without stopping.

On the test grid: three-phase fault at the HV bus of the largest machine in
service, cleared after 100 ms: stable (its angle 46.2° → 72.2° maximum);
after 500 ms that machine slips a pole at 0.672 s and the others stay in
step. Tripping that machine (400 MW, `EvtOutage`) moves the frequency only
to 49.96 Hz, because the external grid has infinite inertia. ComInc took
0.01-0.08 s and ComSim **0.01-0.02 s per simulated second**.

#### Three-winding transformers and shunts for the pandapower export (verified 2026-12-20)

Checked on a scratch project (132 kV slack, two lines, series reactor and
capacitor, ElmTr3 132/33/11 kV 100/60/40 MVA with an HV tap at +2, shunt
capacitor and reactor, loads; removed for good). Names listed from
`datascheme.db` (TypTr3 = ClassId 1090, 151 attributes; it stores no
descriptions or units) and confirmed on the object with `HasAttribute`,
`GetAttributeDescription` and `GetAttributeUnit`.

| Class | Attribute | Notes |
|---|---|---|
| `TypTr3` | `pfe` [kW], `curm3` [%] | "Magnetising Impedance: No Load Losses" / "No Load Current". `curmg`, `pfe3`, `curm` do not exist |
| `TypTr3` | `n3tp0_h`/`_m`/`_l` | "Tap X-Side: Neutral Position" |
| `TypTr3` | `n3tmn_*`, `n3tmx_*`, `du3tp_*` [%], `ph3tr_*` [deg] | Tap range, additional voltage and phase per tap, per winding |
| `TypTr3` | `oltc_h`/`_m`/`_l`, `itapos`, `itapzdep`, `itapzside` | On-load tap changer; "Tap Modelled at: Star Point / Terminals"; tap-dependent impedance |
| `TypTr3` | `i3loc` | Position of the magnetising impedance (star point / HV / MV / LV side) |
| `TypTr3` | `nt3ag_h`/`_m`/`_l` [*30deg], `tr3cn_h`/`_m`/`_l` | Phase shift and vector group ("YN" by default) |
| `TypTr3` | `uk0hm`, `uk0ml`, `uk0hl`, `ur0hm`, `ur0ml`, `ur0hl`, `cr0m3` | Zero sequence (not used by the export) |
| `ElmTr3` | `c:n3tap_h`, `c:n3tap_m`, `c:n3tap_l` | "Current Tap Position (HV/MV/LV)" after the LF |
| `ElmShnt` | `c:ncapa` | "Number of Stages in Parallel" after the LF (2.0 with `ncapa` = 2) |

Defaults of a new `TypTr3`: `i3loc` = 0 (magnetising branch at the star
point), `itapos` = 0 (tap at the star point), `itapzdep` = 0, `oltc_h` = 0.
`ElmTr3` has no `i3loc`/`itapos`.

The descriptions of `uktr3_*`/`pcut3_*` name only the pair of windings, not
the reference power. The PF vs pandapower comparison settles it (pandapower:
the smaller rating of each pair): with the tap at the terminals (`itapos` =
1) and `runpp(trafo3w_losses="star")` PF and pandapower agree exactly
(ΔU 0.0000 pu at every bus, TR3 HV Q 25.459 / 25.457 Mvar, losses 1.93 /
1.93 MW); with no-load data 0 and the tap at neutral, too. With PF's
default tap at the star point and +2 taps of 1.25 %, pandapower with the
tap at the terminals is 0.003 pu off at MV/LV, and pandapower's
`tap_at_star_point=True` is 0.025 pu off (it hardly moves the voltage).
Shunts and series elements agreed within 0.05 MW / 0.4 Mvar (the rest
follows from the voltage difference).

Output-window messages of an RMS run that does not converge:
see `docs/powerfactory_notes.md` (RMS simulation).

### Pending verification

Nothing pending.

## Single-line diagram (IntGrfnet / IntGrf / IntGrfcon), verified 2026-11-11

| Class | Attribute | Notes |
|---|---|---|
| `IntGrfnet` | `pDataFolder` | Diagrams in the "Diagrams" folder; inside, `Layers` and `Settings` (`SetGrfpage` "Format") |
| `IntGrf` | `pDataObj`, `sSymNam`, `rCenterX`, `rCenterY`, `iRot`, `rSizeX`, `rSizeY`, `iLevel`, `iVis` | `sSymNam`: `TermStrip`/`PointTerm` (buses), `d_lin`, `d_tr2`, `d_load`, `d_symg`, `d_genstat`, `d_svs`, `d_net`. Half-width of a `TermStrip` = `rSizeX` × 13.125. Grid 4.375. **y grows upwards** |
| `IntGrfcon` | `iDatConNr`, `points` | `points` = real polyline `[[x, y], ...]` (from the symbol terminal to the bus); `iDatConNr` 0 = `bus1`/`bushv`. **`rX`/`rY` are a view padded to 20 with −1: writing them creates points (−1, −1)**; always write `points` |
| `iRot` | — | Two ports (`d_lin`, `d_tr2`): `atan2(dx, −dy)` towards connection 1 (in `d_lin` the first point is the centre). One port: that formula on the terminal + 180 |
| `SetVitxt` | `chars`, `iLines`, `format`, `center_x`, `center_y`, `rotate`, `iKeepPos`, `iBoxRefPt` | Labels, children of the `IntGrf`; they move with the symbol. **Verified 2026-11-26:** the name label is called `Label<sSymNam>` (`Labeld_lin`, `LabelTermStrip`, `Labeld_tr2`...), with `format` = `Grf\Label.IntFormsel`; result boxes are `ResElm...` (`Grf\Result`). `chars` = visible characters: PF cuts the name and adds ".." ("OHL132 Ab.." with 9). The default label is in `\Sys\Lib\Grf\Symbols\SGL\<sSymNam>.IntSym` (d_lin 9, d_tr2 9, TermStrip 12, d_symg 9); the `IntGrf` only has its own `SetVitxt` (with the same name, which replaces it) if it was edited by hand. `app` has no `SearchObject`: use `app.GetGlobalLibrary().GetParent().SearchObject(path)`. Copying the symbol's label with `IntGrf.AddCopy(...)` and changing `chars` widens the label without moving it (`pfauto fit-labels`). Position (verified with the exported PDF, 2026-11-26): diagram coordinates in mm from the lower-left corner of the sheet (A1 PDF: x = 2.8346·x, y = 1683.8 − 2.8346·y); `center_x/center_y` in sheet mm with y upwards, except on `d_lin` with `iRot` 90/270, where they are rotated (Δx_pdf = 2.8346·Δcy, Δy_pdf = 2.8346·Δcx) |

In engine mode `app.GetGraphicsBoard()` returns `None`: the diagram cannot be
exported to an image.
