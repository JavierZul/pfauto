"""Explore the short-circuit, OPF and quasi-dynamic commands of PowerFactory.

Usage (GUI closed, licence available):

    pfauto explore-commands

It recreates the two-bus validation project (as pfauto validate-two-bus does)
and, in its study case, for ComShc, ComOpf and ComStatsim:
- tries to list their attributes (several API forms; it records which works);
- reads a list of candidate attributes;
- runs it and saves the exit code and the output window (if the module
  licence is missing, PF says so there);
- after the short circuit, reads candidate result attributes on the buses.

It only touches the validation project. It writes
output/exploration/commands_<date>.json.
"""

import json
import sys
from datetime import datetime

from pfauto import cli, config
from pfauto.connection import connect
from pfauto.models.two_bus import TwoBusCase, validate

CANDIDATES = {
    "ComShc": ["iopt_mde", "iopt_shc", "iopt_cur", "iopt_allbus", "shcobj", "cfac",
               "iopt_cfac", "c_fac", "Rf", "Xf", "Tbrk", "Tb", "tbrk", "iopt_asc",
               "iopt_lod", "iopt_cnf", "iopt_net", "ildfinit", "iopt_dfr", "ipeak",
               "iopt_ip", "iopt_ib", "iopt_lgnd", "frmLimitsBrc", "ifrmLmt"],
    "ComOpf": ["iopt_ACDC", "iopt_obj", "iopt_pd", "iopt_qd", "iopt_trf", "iopt_sht",
               "iopt_genP", "iopt_genQ", "iopt_brnch", "iopt_bus", "iopt_lod",
               "iopt_add", "iopt_svc", "iopt_svs", "iopt_bdr", "iopt_brl", "iopt_vlim",
               "iopt_blim", "iopt_glim", "iopt_ib", "iopt_lp", "iopt_method", "iInit",
               "iopt_rel", "iopt_cnt", "ilim_bus", "ilim_brc", "iopt_opfmode"],
    "ComStatsim": ["iopt_net", "calcPeriod", "periodStart", "periodEnd", "startTime",
                   "endTime", "stepSize", "stepUnit", "iopt_stp", "tstart", "tstop",
                   "dt", "doPar", "iopt_simmode", "resultsVariables", "results",
                   "p_resvar", "calcMode", "iopt_lim", "i_calcTyp"],
}
SHC_RESULTS = ["m:Ikss", "m:Skss", "m:ip", "m:Ib", "m:Sb", "m:Ith", "m:ikss",
               "m:I0x3", "m:R", "m:X", "m:Zk", "m:phiikss", "m:Ikss:A", "m:Iks"]


def as_text(v):
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    if isinstance(v, (list, tuple)):
        return [as_text(x) for x in v]
    try:
        return f"<{v.GetClassName()}> {v.loc_name}"
    except Exception:
        return repr(v)


def read(obj, names):
    out = {}
    for n in names:
        try:
            out[n] = as_text(obj.GetAttribute(n))
        except Exception as exc:
            out[n] = f"ERROR: {exc}"[:120]
    return out


def list_attributes(obj):
    """Try several ways of listing attributes and return the first that works."""
    attempts = []
    for label, f in [
        ("GetAvailableAttributesAsJson()", lambda: obj.GetAvailableAttributesAsJson()),
        ("GetAvailableAttributesAsJson(0)", lambda: obj.GetAvailableAttributesAsJson(0)),
        ("GetAvailableAttributesAsJson('')", lambda: obj.GetAvailableAttributesAsJson("")),
        ("GetAttributeNames()", lambda: obj.GetAttributeNames()),
    ]:
        try:
            r = f()
            return {"method": label, "value": as_text(r), "attempts": attempts}
        except Exception as exc:
            attempts.append(f"{label}: {exc}"[:200])
    return {"method": None, "value": None, "attempts": attempts}


def output_window(app):
    try:
        return [str(x) for x in app.GetOutputWindow().GetContent()]
    except Exception as exc:
        return [f"ERROR reading the output window: {exc}"]


def main(argv: list[str] | None = None) -> int:
    # No options; the parser gives --help and rejects unknown arguments.
    cli.command_parser(__name__, __doc__).parse_args(argv)
    app = connect()
    app.ClearOutputWindow()
    print("Recreating the two-bus validation project...")
    if not validate(app, TwoBusCase(), show=False):
        print("The two-bus validation does not pass: stopping.")
        return 1

    buses = app.GetCalcRelevantObjects("*.ElmTerm")
    report = {"date": datetime.now().isoformat(timespec="seconds"), "commands": {}}
    for cls, candidates in CANDIDATES.items():
        print(f"\n=== {cls}")
        cmd = app.GetFromStudyCase(cls)
        if cmd is None:
            print("  GetFromStudyCase returned None")
            report["commands"][cls] = {"exists": False}
            continue
        data = {"exists": True, "name": cmd.loc_name,
                "methods": [m for m in dir(cmd) if not m.startswith("_")],
                "attribute_list": list_attributes(cmd),
                "candidates": read(cmd, candidates)}
        app.ClearOutputWindow()
        try:
            code = cmd.Execute()
        except Exception as exc:
            code = f"EXCEPTION: {exc}"
        data["execute"] = as_text(code)
        data["output_window"] = output_window(app)
        print(f"  Execute() -> {code}")
        for line in data["output_window"][-15:]:
            print(f"    {line}")
        if cls == "ComShc":
            data["bus_results"] = {b.loc_name: read(b, SHC_RESULTS) for b in buses}
            for b, r in data["bus_results"].items():
                ok = {k: v for k, v in r.items() if not str(v).startswith("ERROR")}
                print(f"  {b}: {ok}")
        report["commands"][cls] = data

    folder = config.output_dir(config.load()) / "exploration"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"commands_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
