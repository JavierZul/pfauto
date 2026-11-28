"""Automatic pruning: which elements can be removed without violations.

Usage (GUI closed, licence available; better on a copy of the project):

    python scripts/prune.py --project "MyProject - copy" --scenario "RES scenario" --condensers
    python scripts/prune.py --project "..." --scenario "..." --elements "OHL132 North-South 2" "SVS East" [--n1] [--greedy [--apply]]

Candidates: --elements (names) and/or --condensers (in-service synchronous
machines with P = 0). By default each one is tried on its own; with
--greedy they are removed in the given order and accumulate. Criterion: load
flow within the limits of config/settings.toml; with --n1, also N-1 secure
(slow: one N-1 per candidate, and it regenerates the study case's ComOutage).

The model is left as it was except with --greedy --apply, which leaves the
removed elements out of service and saves the scenario and the log (the
projects of [protection] in settings.toml refuse it or need --confirm).

It writes output/pruning_<scenario>_<date>.csv (and pruning_log_*.csv if applied).
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import cli, config  # noqa: E402
from pfauto.analysis import pruning  # noqa: E402
from pfauto.project import activate_scenario, save_active_scenario  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, repeatable=False, required=True)
    parser.add_argument("--elements", nargs="+", default=[])
    parser.add_argument("--condensers", action="store_true",
                        help="add the synchronous condensers as candidates")
    parser.add_argument("--n1", action="store_true", help="also require a secure N-1")
    parser.add_argument("--greedy", action="store_true", help="accumulate removals in order")
    cli.add_apply_arg(parser,
                      help="with --greedy: leave the removed ones out and save the scenario")
    cli.add_confirm_arg(parser)
    args = parser.parse_args()
    if args.apply and not args.greedy:
        parser.error("--apply only makes sense with --greedy")

    cfg = config.load()
    if args.apply:
        cli.check_write(cfg, args, parser=parser)
    lim = config.limits(cfg)
    app = cli.open_project(args, cfg)
    activate_scenario(app, args.scenario)

    candidates = pruning.find_candidates(app, args.elements) if args.elements else []
    if args.condensers:
        candidates += [g for g in pruning.synchronous_condensers(app) if g not in candidates]
    if not candidates:
        parser.error("no candidates: use --elements and/or --condensers")
    print(f"{len(candidates)} candidates: {', '.join(c.loc_name for c in candidates)}")
    criterion = pruning.n1_criterion(lim) if args.n1 else pruning.lf_criterion(lim)

    output = config.output_dir(cfg)
    stamp = f"{cli.safe_name(args.scenario)}_{datetime.now():%Y%m%d_%H%M%S}"
    if args.greedy:
        table, log = pruning.greedy_prune(app, candidates, criterion, apply=args.apply)
        removed = table.loc[table["removed"], "element"].tolist()
        print(f"\nCan be removed together ({len(removed)}): {', '.join(removed) or 'none'}")
        if args.apply and not log.empty:
            log_path = output / f"pruning_log_{stamp}.csv"
            log.to_csv(log_path, index=False)
            save_active_scenario(app)
            print(f"Applied and scenario saved. Previous values: {log_path}")
    else:
        initial, table = pruning.try_one_by_one(app, candidates, criterion)
        if not initial.ok:
            print(f"\nNote: the starting case already has violations ({initial.worst}); "
                  "'removable' = no violations after removing the element.")
        redundant = table.loc[table["removable"].eq(True), "element"].tolist()
        print(f"\nEach of these can be removed on its own: {', '.join(redundant) or 'none'}")

    path = output / f"pruning_{stamp}.csv"
    table.to_csv(path, index=False)
    print("\n" + table.to_string(index=False))
    print(f"\nTable in: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
