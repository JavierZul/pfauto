"""Export a project to .pfd, import it again and check that the LF matches.

Usage (PowerFactory GUI closed, licence available):

    pfauto export-pfd --project "MyProject" [--output output/MyProject.pfd]
    pfauto export-pfd --project "MyProject" --no-import

1. Export the project (CompfdExport) to --output (default
   output/<project>.pfd). The project is not modified.
2. Import the .pfd (CompfdImport) into the user folder and rename the
   imported copy to "<project> - pfd import test" (deleting an existing one
   first; a long project name is shortened so that the name fits in the 40
   characters PowerFactory allows). Deleted objects (that copy and the temporary export/import
   commands) are also removed from the PowerFactory recycle bin.
3. In each operation scenario run the LF on the original and on the copy and
   compare voltages, loadings and interconnection. Exit 0 if they match.

The imported copy is left in the user folder so that it can be opened in the GUI.
"""

import sys
from pathlib import Path

from pfauto import cli, config
from pfauto.analysis.limits import analyze_load_flow
from pfauto.connection import connect
from pfauto.project import activate_project, delete_for_good, iter_scenarios

TOL_U = 1e-4         # pu
TOL_LOADING = 0.05   # percentage points
NAME_MAX = 40        # PowerFactory cuts object names (loc_name) to 40 characters
COPY_SUFFIX = " - pfd import test"


def copy_name(project: str) -> str:
    """Name of the re-imported copy: "<project> - pfd import test", with the
    project name shortened so that the whole name fits in NAME_MAX (otherwise
    PF cuts the end and the copy cannot be found again by its name)."""
    name = project[:NAME_MAX - len(COPY_SUFFIX)] + COPY_SUFFIX
    if name == project:
        raise ValueError(f"The copy would have the name of the project itself: '{project}'")
    return name


def _project(user, name):
    found = user.GetContents(f"{name}.IntPrj")
    return found[0] if found else None


def _deactivate(app):
    active = app.GetActiveProject()
    if active is not None:
        active.Deactivate()


def export(app, prj, path: Path):
    user = app.GetCurrentUser()
    cmd = user.CreateObject("CompfdExport", "pfauto export pfd")
    try:
        cmd.g_objects = [prj]
        cmd.g_file = str(path)
        err = cmd.Execute()
    finally:
        delete_for_good(app, cmd)
    if err or not path.exists():
        raise RuntimeError(f"CompfdExport failed (code {err}); {path} does not exist")


def import_pfd(app, path: Path, new_name: str):
    user = app.GetCurrentUser()
    old = _project(user, new_name)
    if old is not None:
        delete_for_good(app, old)
    before = {o.loc_name for o in user.GetContents("*.IntPrj")}
    cmd = user.CreateObject("CompfdImport", "pfauto import pfd")
    try:
        cmd.g_file = str(path)
        cmd.g_target = user
        err = cmd.Execute()
    finally:
        delete_for_good(app, cmd)
    new = [o for o in user.GetContents("*.IntPrj") if o.loc_name not in before]
    if err or len(new) != 1:
        raise RuntimeError(f"CompfdImport failed (code {err}); new projects: "
                           f"{[o.loc_name for o in new]}")
    new[0].loc_name = new_name
    if new[0].loc_name != new_name:          # PF changed it (too long, or taken)
        raise RuntimeError(f"The imported copy is called '{new[0].loc_name}', "
                           f"not '{new_name}'")
    return new[0]


def results(app, project: str, study_case: str | None) -> dict:
    activate_project(app, project, study_case)
    lim = config.limits(config.load())
    out = {}
    for sc in iter_scenarios(app):
        out[sc.loc_name] = analyze_load_flow(app, lim)
    _deactivate(app)
    return out


def compare(a, b) -> list[str]:
    failures = []
    for sc, lf_a in a.items():
        lf_b = b.get(sc)
        if lf_b is None:
            failures.append(f"{sc}: missing in the imported copy")
            continue
        ba = lf_a.buses.set_index("bus")["u_pu"]
        bb = lf_b.buses.set_index("bus")["u_pu"]
        du = (ba - bb.reindex(ba.index)).abs().max()
        ra = lf_a.branches.set_index("element")["loading_pct"]
        rb = lf_b.branches.set_index("element")["loading_pct"]
        dc = (ra - rb.reindex(ra.index)).abs().max()
        print(f"  {sc:28s} max|dU| = {du:.2e} pu   max|dloading| = {dc:.2e} %   "
              f"violations {len(lf_a.violations)} / {len(lf_b.violations)}")
        if not (du <= TOL_U and dc <= TOL_LOADING) or len(ba) != len(bb) or len(ra) != len(rb):
            failures.append(sc)
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_output_arg(parser)
    parser.add_argument("--no-import", action="store_true")
    args = parser.parse_args(argv)

    cfg = config.load()
    path = cli.output_path(args, cfg, f"{args.project}.pfd").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    app = connect(cfg)
    user = app.GetCurrentUser()
    prj = _project(user, args.project)
    if prj is None:
        print(f"Project '{args.project}' does not exist")
        return 1

    _deactivate(app)
    if path.exists():
        path.unlink()
    export(app, prj, path)
    print(f"Exported: {path} ({path.stat().st_size / 1e6:.1f} MB)")
    if args.no_import:
        return 0

    copy = copy_name(args.project)
    import_pfd(app, path, copy)
    print(f"Imported as '{copy}'")

    print("LF in every scenario (original / imported):")
    failures = compare(results(app, args.project, args.study_case),
                       results(app, copy, args.study_case))
    if failures:
        print(f"They do NOT match: {failures}")
        return 2
    print("The imported .pfd reproduces the LF of the original project in every scenario.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
