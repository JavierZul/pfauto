"""Three-phase short circuit at every bus against the breaking capacity.

Usage (GUI closed, licence available):

    python scripts/run_short_circuit.py --project "MyProject" [--scenario "..."]... [--output folder]

For each scenario (default: the active one): the study case's ComShc and a
table per bus (Ik'', Sk'', ip, Ib) with the assumed breaking capacity of
[short_circuit] in config/settings.toml. It does not modify the network or
the scenarios (the ComShc options that are changed are restored).

It writes output/shc_<project>_<date>/shc_<scenario>.csv. Exit code 2 if
any bus exceeds the breaking capacity.
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import config  # noqa: E402
from pfauto.analysis.short_circuit import OVER_BREAKING, short_circuit_table  # noqa: E402
from pfauto.calculations.short_circuit import run_short_circuit  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.project import activate_project, iter_scenarios  # noqa: E402


def _safe(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def analyse(app, sc, name: str, output: Path) -> bool:
    run_short_circuit(app)
    table = short_circuit_table(app, sc)
    table.to_csv(output / f"shc_{_safe(name)}.csv", index=False)
    bad = table[table["status"] == OVER_BREAKING]
    print(f"\n{name}: max Ik'' {table['Ikss_kA'].max():.2f} kA "
          f"({table.iloc[0]['bus'] if not table.empty else '-'}), "
          f"{len(bad)} buses above the breaking capacity")
    print(table.head(10).to_string(index=False))
    return bad.empty


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None)
    parser.add_argument("--scenario", action="append", default=None,
                        help="operation scenario (repeatable); default: the active one")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    cfg = config.load()
    sc = config.short_circuit(cfg)
    output = Path(args.output) if args.output else (
        config.output_dir(cfg) / f"shc_{_safe(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = connect(cfg)
    activate_project(app, args.project, args.study_case)
    ok = True
    if args.scenario:
        for scenario in iter_scenarios(app, args.scenario):
            ok &= analyse(app, sc, scenario.loc_name, output)
    else:
        active = app.GetActiveScenario()
        ok = analyse(app, sc, active.loc_name if active else "active", output)
    print(f"\nTables in: {output}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
