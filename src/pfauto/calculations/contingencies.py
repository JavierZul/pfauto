"""N-1 contingencies with the PowerFactory tool (Contingency Analysis).

PowerFactory 2026 SP3 objects (docs/verified_attributes.md):

- ComSimoutage ("Contingency Analysis", in the study case): holds the
  contingencies (ComOutage). `Execute()` runs the full native analysis and
  writes to its ElmRes (`p_rescnt`), which only records what exceeds its
  recording limits (`loadmax`, `vlmin`, `vlmax`).
- ComNmink ("Contingency Definition", in the study case): generates the
  contingencies. With `iopt_cmd = 1` it creates them as ComOutage inside the
  ComSimoutage (with 0 or 2 it creates "fault cases" in the Operational
  Library). It also includes out-of-service elements, so they are filtered
  afterwards.
- ComOutage: `Elms` = elements it trips; `Execute()` computes that
  contingency and leaves the results in memory. BEWARE: it returns 0 even if
  the load flow does NOT converge (it leaves meaningless results, e.g.
  loadings of 641588 %); convergence is checked with `app.IsLdfValid()`
  (1 = valid results).
  It does not touch the network: the tripped element keeps outserv = 0,
  although it has no results (`c:loading` does not exist). A later load flow
  returns the base case. `SetObjs(list)` sets the elements of a ComOutage
  created by script.

Outage of a transformer that leaves a generator alone at its bus (single
step-up transformer): PF leaves that generator in an island without load,
which it cannot solve (it does not converge or gives a meaningless result:
the main grid does not lose its power). Physically, losing the step-up
transformer means losing the plant, so prepare_contingencies adds those
generators to the transformer's contingency. That way the native PF
analysis and analysis.n1 compute the same thing.

These functions create and delete ComOutage inside the ComSimoutage of the
active study case, but do not modify the network or the scenarios.
"""

from __future__ import annotations

from pfauto.attributes import get

N1_CLASSES = ("ElmLne", "ElmSym", "ElmTr2")
EQUIVALENT_NAME = "pfauto equivalent"

# ComNmink option that enables each element class
_CLASS_OPTION = {"ElmLne": "iopt_lne", "ElmSym": "iopt_sym", "ElmTr2": "iopt_trf"}
# ComNmink options that are changed (and restored at the end)
_NMINK_OPTIONS = ("iopt_cmd", "iopt_n1", "iopt_n2", "iopt_nc", "iopt_lne",
                  "iopt_sym", "iopt_trf", "iopt_scap", "iopt_sreac", "optSel")


def contingency_command(app):
    """ComSimoutage of the active study case (created if it does not exist)."""
    sim = app.GetFromStudyCase("ComSimoutage")
    if sim is None:
        raise RuntimeError("Could not get the ComSimoutage of the study case")
    return sim


def elements(cnt) -> list:
    """Elements tripped by a ComOutage (without the None of broken references)."""
    return [e for e in (get(cnt, "Elms") or []) if e is not None]


_BRANCHES = {"ElmLne": ("bus1", "bus2"), "ElmTr2": ("bushv", "buslv"),
             "ElmTr3": ("bushv", "busmv", "buslv"), "ElmCoup": ("bus1", "bus2")}


def _terminal(obj, side):
    return get(get(obj, side), "cterm")


def isolated_generators(app, transformer) -> list:
    """In-service generators left alone if `transformer` trips: those at a
    bus of the transformer that no other in-service branch reaches."""
    gens = []
    for side in _BRANCHES["ElmTr2"]:
        term = _terminal(transformer, side)
        if term is None:
            continue
        other_branch = any(
            r != transformer and not get(r, "outserv", 0)
            and any(_terminal(r, s) == term for s in sides)
            for cls, sides in _BRANCHES.items()
            for r in app.GetCalcRelevantObjects(f"*.{cls}"))
        if other_branch:
            continue
        gens += [g for cls in ("ElmSym", "ElmGenstat")
                 for g in app.GetCalcRelevantObjects(f"*.{cls}")
                 if not get(g, "outserv", 0) and _terminal(g, "bus1") == term]
    return gens


def prepare_contingencies(app, classes=N1_CLASSES) -> list:
    """Regenerate the list of N-1 contingencies of the ComSimoutage.

    Deletes **all** the ComOutage in the ComSimoutage (the list is rebuilt
    from the current network on every run), generates one per element with
    ComNmink and keeps only those of a single in-service element of
    `classes`. To that of a transformer that leaves generators alone at its
    bus it adds those generators (isolated_generators). The ComNmink options
    are restored at the end.

    Returns the ComOutage sorted by class (in the order of `classes`) and by
    name.
    """
    unknown = set(classes) - set(_CLASS_OPTION)
    if unknown:
        raise ValueError(f"Classes not supported for N-1: {sorted(unknown)}")

    sim = contingency_command(app)
    nmink = app.GetFromStudyCase("ComNmink")
    if nmink is None:
        raise RuntimeError("Could not get the ComNmink of the study case")

    for cnt in sim.GetContents("*.ComOutage"):
        cnt.Delete()

    previous = {a: nmink.GetAttribute(a) for a in _NMINK_OPTIONS}
    try:
        nmink.iopt_cmd = 1        # create ComOutage in the ComSimoutage
        nmink.iopt_n1 = 1
        nmink.iopt_n2 = 0
        nmink.iopt_nc = 0
        nmink.iopt_scap = 0
        nmink.iopt_sreac = 0
        nmink.optSel = 0          # whole system
        for cls, option in _CLASS_OPTION.items():
            nmink.SetAttribute(option, int(cls in classes))
        code = nmink.Execute()
        if code != 0:
            raise RuntimeError(f"ComNmink failed to generate the contingencies (code {code})")
    finally:
        for a, v in previous.items():
            nmink.SetAttribute(a, v)

    valid = []
    for cnt in sim.GetContents("*.ComOutage"):
        elms = elements(cnt)
        if (len(elms) == 1 and elms[0].GetClassName() in classes
                and not get(elms[0], "outserv", 0)):
            valid.append(cnt)
            if elms[0].GetClassName() == "ElmTr2":
                gens = isolated_generators(app, elms[0])
                if gens and cnt.SetObjs([elms[0]] + gens) != 0:
                    raise RuntimeError(f"Could not add {[g.loc_name for g in gens]} "
                                       f"to contingency '{cnt.loc_name}'")
        else:
            cnt.Delete()
    order = {c: i for i, c in enumerate(classes)}
    return sorted(valid, key=lambda c: (order[elements(c)[0].GetClassName()], c.loc_name))


def run_contingency(app, cnt) -> None:
    """Compute a contingency with the study case's load flow and leave the
    results in memory. RuntimeError if it does not converge.

    The code of `Execute()` is not enough: it also returns 0 when the load
    flow does not converge. That is why `app.IsLdfValid()` is checked too.
    """
    code = cnt.Execute()
    if code != 0:
        raise RuntimeError(f"Contingency '{cnt.loc_name}' did not converge (code {code})")
    if not app.IsLdfValid():
        raise RuntimeError(f"Contingency '{cnt.loc_name}' did not converge "
                           "(Execute() = 0, but IsLdfValid() = 0)")


def run_elements(app, elms) -> None:
    """Compute the contingency that trips all of `elms` at once.

    Uses an auxiliary ComOutage ("pfauto equivalent") inside the
    ComSimoutage, which is reused; delete_equivalent() removes it.
    """
    sim = contingency_command(app)
    existing = sim.GetContents(f"{EQUIVALENT_NAME}.ComOutage")
    cnt = existing[0] if existing else sim.CreateObject("ComOutage", EQUIVALENT_NAME)
    if cnt is None:
        raise RuntimeError("Could not create the auxiliary contingency")
    cnt.SetObjs(list(elms))
    expected = sorted(e.loc_name for e in elms)
    if sorted(e.loc_name for e in elements(cnt)) != expected:
        raise RuntimeError(f"The auxiliary contingency does not trip {expected}")
    run_contingency(app, cnt)


def delete_equivalent(app) -> None:
    """Remove the auxiliary ComOutage of run_elements(), if it exists."""
    sim = contingency_command(app)
    for cnt in sim.GetContents(f"{EQUIVALENT_NAME}.ComOutage"):
        cnt.Delete()


def run_full_analysis(app) -> object:
    """Run the native PF Contingency Analysis with all the contingencies of
    the ComSimoutage. Returns its ElmRes (to inspect it in the GUI)."""
    sim = contingency_command(app)
    code = sim.Execute()
    if code != 0:
        raise RuntimeError(f"The PF Contingency Analysis failed (code {code})")
    return get(sim, "p_rescnt")


# Reports of ComCntreport ("Contingency Analysis Tabular Reports") that are
# enabled: worst loadings, loading and voltage violations per contingency,
# minimum and maximum voltage and non-converged cases.
_REPORTS = ("iopt_ml", "iopt_vcl", "iopt_vcv", "iopt_mml", "iopt_mmu", "iopt_nc")
_REPORT_OPTIONS = _REPORTS + ("iopt_lv", "iopt_mde", "iopt_maxl", "iopt_vmin", "iopt_vmax")


def native_report(app, loading_pct: float, u_min: float, u_max: float) -> list[str]:
    """Native PF tabular report of the last Contingency Analysis, as text.

    Runs the study case's ComCntreport with output to the output window
    (iopt_mde = 0; with 1 it opens a table window, which only exists in the
    GUI) and returns its lines. The command options are restored. It only
    shows what the ComSimoutage recorded (its loadmax, vlmin, vlmax).
    """
    rep = app.GetFromStudyCase("ComCntreport")
    if rep is None:
        raise RuntimeError("Could not get the ComCntreport of the study case")
    previous = {a: rep.GetAttribute(a) for a in _REPORT_OPTIONS}
    window = app.GetOutputWindow()
    try:
        rep.iopt_mde = 0
        rep.iopt_lv = 0
        for a in _REPORTS:
            rep.SetAttribute(a, 1)
        rep.iopt_maxl, rep.iopt_vmin, rep.iopt_vmax = loading_pct, u_min, u_max
        window.Clear()
        code = rep.Execute()
        if code != 0:
            raise RuntimeError(f"The contingency report failed (code {code})")
        return [str(line) for line in window.GetContent()]
    finally:
        for a, v in previous.items():
            rep.SetAttribute(a, v)


class PFRunner:
    """The PowerFactory operations used by analysis.n1, grouped so that tests
    can replace them with fake objects."""

    def __init__(self, app):
        self.app = app

    def contingency(self, cnt) -> None:
        run_contingency(self.app, cnt)

    def elements(self, elms) -> None:
        run_elements(self.app, elms)

    def cleanup(self) -> None:
        delete_equivalent(self.app)
