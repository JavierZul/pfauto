"""Report of several operation scenarios in one step.

For each scenario: load flow and limits (`analysis.limits`), dispatch and
balance with losses (`export.tables`), demand composition
(`analysis.demand`) and, if requested, N-1 (`analysis.n1`). The result is
written to an Excel file (one sheet per table) and to an HTML page that
opens in the browser.

Reading from PF happens in `collect_scenarios`; the rest (`sheets`,
`write_*`) are pure functions on DataFrames, testable without PowerFactory.

Beware with `n1=True`: `prepare_contingencies` deletes and regenerates the
study case's ComOutage (it does not touch the network or the scenarios),
just like scripts/run_n1.py.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from pfauto.analysis.demand import check_demand
from pfauto.analysis.limits import OK, LoadFlowResult, analyze_load_flow
from pfauto.config import Demand, Limits, Res, Technologies
from pfauto.export import tables as tb

# Summary states
SCENARIO_OK = "OK"
SCENARIO_VIOLATIONS = "VIOLATIONS"
SCENARIO_NOT_CONVERGED = "NOT_CONVERGED"


@dataclass
class ScenarioData:
    """What was read from PF in a scenario. `lf` is None if the LF did not converge."""
    name: str
    lf: LoadFlowResult | None
    dispatch: pd.DataFrame = field(default_factory=pd.DataFrame)
    loads: pd.DataFrame = field(default_factory=pd.DataFrame)
    demand_issues: list[str] = field(default_factory=list)
    n1: object | None = None          # analysis.n1.N1Result
    error: str = ""


# ---------------------------------------------------------------------------
# Reading from PowerFactory
# ---------------------------------------------------------------------------

def read_scenario(app, name: str, lim: Limits, dem: Demand | None = None,
                  res: Res | None = None, n1: bool = False,
                  demand_mw: float | None = None,
                  technologies: Technologies | None = None) -> ScenarioData:
    """Analyse the scenario that is active (it does not activate it)."""
    try:
        lf = analyze_load_flow(app, lim)
    except RuntimeError as exc:
        return ScenarioData(name, None, error=str(exc))
    data = ScenarioData(name, lf,
                        dispatch=tb.dispatch_table(app, name, res, technologies),
                        loads=tb.loads_table(app, name, dem))
    if dem is not None:
        data.demand_issues = check_demand(app, dem, demand_mw).problems
    if n1:
        # imported here: N-1 pulls in calculations.contingencies, only needed with n1
        from pfauto.analysis.n1 import analyze_n1
        from pfauto.calculations.contingencies import prepare_contingencies
        data.n1 = analyze_n1(app, lim, prepare_contingencies(app))
    return data


def collect_scenarios(app, lim: Limits, scenarios: list[str] | None = None,
                      dem: Demand | None = None, res: Res | None = None,
                      n1: bool = False, progress=print,
                      technologies: Technologies | None = None) -> list[ScenarioData]:
    """Go through the scenarios (all, or those in `scenarios`) and analyse
    each one. At the end the scenario that was active at the start is
    active again."""
    from pfauto.project import iter_scenarios
    out = []
    for sc in iter_scenarios(app, scenarios):
        data = read_scenario(app, sc.loc_name, lim, dem, res, n1, technologies=technologies)
        if progress:
            progress(f"  {sc.loc_name}: {status(data)}")
        out.append(data)
    return out


# ---------------------------------------------------------------------------
# Tables (pure)
# ---------------------------------------------------------------------------

def status(d: ScenarioData) -> str:
    if d.lf is None:
        return SCENARIO_NOT_CONVERGED
    return SCENARIO_OK if d.lf.ok else SCENARIO_VIOLATIONS


def _summary_row(d: ScenarioData) -> dict:
    if d.lf is None:
        row = {"scenario": d.name}
    elif d.dispatch.empty or d.loads.empty:
        row = {"scenario": d.name}
        if not d.lf.buses.empty:
            row.update(u_min_pu=round(d.lf.buses["u_pu"].min(), 4),
                       u_max_pu=round(d.lf.buses["u_pu"].max(), 4))
    else:
        row = tb.scenario_summary(d.name, d.dispatch, d.loads, d.lf)
    row["status"] = status(d)
    row["violations"] = 0 if d.lf is None else len(d.lf.violations)
    row["demand_check"] = "OK" if not d.demand_issues else f"{len(d.demand_issues)} issue(s)"
    if d.n1 is not None:
        r = d.n1.summary
        row["n1_contingencies"] = len(r)
        row["n1_secure"] = int(r["secure"].astype(bool).sum())
        row["n1_max_loading_pct"] = (round(float(r["max_loading_pct"].max()), 1)
                                     if r["max_loading_pct"].notna().any() else None)
    if d.error:
        row["error"] = d.error
    return row


def _join(data, f) -> pd.DataFrame:
    parts = [f(d).assign(scenario=d.name) for d in data if d.lf is not None]
    parts = [p for p in parts if not p.empty]
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts, ignore_index=True)
    return df[["scenario"] + [c for c in df.columns if c != "scenario"]]


def sheets(data: list[ScenarioData]) -> dict[str, pd.DataFrame]:
    """Sheets of the report: Summary, Violations, Demand issues, Buses,
    Branches, Generators, Dispatch and, if there is N-1, N-1 and N-1
    violations."""
    out = {
        "Summary": pd.DataFrame([_summary_row(d) for d in data]),
        "Violations": _join(data, lambda d: d.lf.violations),
        "Demand issues": pd.DataFrame(
            [{"scenario": d.name, "issue": p} for d in data for p in d.demand_issues],
            columns=["scenario", "issue"]),
        "Buses": _join(data, lambda d: d.lf.buses),
        "Branches": _join(data, lambda d: d.lf.branches),
        "Generators": _join(data, lambda d: d.lf.generators),
        "Dispatch": (pd.concat([d.dispatch for d in data if not d.dispatch.empty],
                               ignore_index=True)
                     if any(not d.dispatch.empty for d in data) else pd.DataFrame()),
    }
    if any(d.n1 is not None for d in data):
        with_n1 = [d for d in data if d.n1 is not None]
        out["N-1"] = _join(with_n1, lambda d: d.n1.summary)
        out["N-1 violations"] = _join(with_n1, lambda d: d.n1.detail)
    return out


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def write_excel(sheets: dict[str, pd.DataFrame], path: Path) -> Path:
    with pd.ExcelWriter(path) as xlsx:
        for name, table in sheets.items():
            table.to_excel(xlsx, sheet_name=name[:31], index=False)
    return path


_CSS = """
:root { --fg:#1d232b; --bg:#ffffff; --muted:#5b6673; --line:#d9dee4; --head:#f2f4f7;
        --bad:#fde3e1; --badfg:#9b1c12; --good:#e3f4e8; --goodfg:#1d6b35; }
@media (prefers-color-scheme: dark) {
  :root { --fg:#e6e9ee; --bg:#14181d; --muted:#9aa4b1; --line:#2c333c; --head:#1d232b;
          --bad:#4a1f1c; --badfg:#ffb4ab; --good:#173a24; --goodfg:#9fe0b0; } }
body { font: 14px/1.45 system-ui, sans-serif; color: var(--fg); background: var(--bg);
       margin: 0 auto; max-width: 1200px; padding: 16px; }
h1 { font-size: 22px; margin: 8px 0 2px; } h2 { font-size: 17px; margin: 28px 0 8px; }
p.meta { color: var(--muted); margin: 0 0 16px; }
.wrap { overflow-x: auto; }
table { border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { border-bottom: 1px solid var(--line); padding: 4px 10px; text-align: right;
         white-space: nowrap; }
th { background: var(--head); position: sticky; top: 0; }
td:first-child, th:first-child { text-align: left; }
td.bad { background: var(--bad); color: var(--badfg); font-weight: 600; }
td.good { background: var(--good); color: var(--goodfg); }
details summary { cursor: pointer; font-weight: 600; margin: 20px 0 8px; }
"""

_GOOD = {OK, SCENARIO_OK, True, "True"}


def _cell(col: str, v) -> str:
    text = "" if v is None or (isinstance(v, float) and pd.isna(v)) else v
    if isinstance(text, float):
        text = f"{text:,.4f}".rstrip("0").rstrip(".")
    cls = ""
    if col in ("status", "secure", "demand_check", "converged"):
        cls = "good" if (v in _GOOD or text == "OK") else "bad"
    return f'<td class="{cls}">{html.escape(str(text))}</td>' if cls else \
        f"<td>{html.escape(str(text))}</td>"


def html_table(df: pd.DataFrame, max_rows: int | None = None) -> str:
    if df.empty:
        return "<p>None.</p>"
    if max_rows is not None:
        df = df.head(max_rows)
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns)
    rows = "".join("<tr>" + "".join(_cell(c, v) for c, v in zip(df.columns, row)) + "</tr>"
                   for row in df.itertuples(index=False))
    return f'<div class="wrap"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'


def write_html(sheets: dict[str, pd.DataFrame], path: Path, title: str) -> Path:
    """Summary, violations and N-1 in view; the rest collapsed."""
    visible = ["Summary", "Violations", "Demand issues", "N-1 violations"]
    parts = [f"<h1>{html.escape(title)}</h1>",
             f'<p class="meta">Generated {datetime.now():%Y-%m-%d %H:%M} by pfauto</p>']
    for name in visible:
        if name in sheets:
            parts.append(f"<h2>{name}</h2>{html_table(sheets[name])}")
    for name, df in sheets.items():
        if name not in visible:
            parts.append(f"<details><summary>{name} ({len(df)} rows)</summary>"
                         f"{html_table(df)}</details>")
    path.write_text(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{_CSS}</style></head>"
        f"<body>{''.join(parts)}</body></html>", encoding="utf-8")
    return path
