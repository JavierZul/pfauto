"""PNG preview of a layout, without PowerFactory."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from pfauto.diagram.layout import HALF_BUS  # noqa: E402

COLOR = {"load": "#d7301f", "gen": "#4a4a4a", "res": "#2e7d32", "svs": "#7b3294",
         "grid": "#1f4ea3", "trafo": "#e08214", "line": "#888888"}
MARKER = {"load": "v", "gen": "o", "res": "P", "svs": "s", "grid": "H", "trafo": "8",
          "line": "."}


def draw(model: dict, pos: dict, path: Path, title: str = "") -> Path:
    fig, ax = plt.subplots(figsize=(22, 14))
    for name, el in model["elements"].items():
        p = pos.get(name)
        if p is None:
            continue
        for pts in p["con"].values():
            ax.plot([q[0] for q in pts], [q[1] for q in pts], "-", lw=0.7,
                    color="#1f4ea3" if "400" in name[:6] else "#444444")
        ax.plot(p["x"], p["y"], MARKER[el["kind"]], color=COLOR[el["kind"]],
                ms=5 if el["kind"] != "line" else 3)
        if el["kind"] in ("load", "gen", "res", "svs", "grid"):
            ax.text(p["x"], p["y"] - 4, name, fontsize=4, ha="center", va="top",
                    rotation=90)
    for name, d in model["buses"].items():
        p = pos[name]
        kv = d["kv"] or 0
        col = "#1f4ea3" if kv >= 300 else ("#d7301f" if kv >= 100 else "#2e7d32")
        if p.get("sx") is None:
            ax.plot(p["x"], p["y"], "o", color=col, ms=5)
        else:
            half = p["sx"] * HALF_BUS
            ax.plot([p["x"] - half, p["x"] + half], [p["y"], p["y"]], "-", lw=3, color=col)
        ax.text(p["x"] - (p.get("sx") or 0) * HALF_BUS, p["y"] + 1.5, name,
                fontsize=5, color=col, va="bottom")
    ax.set_aspect("equal")      # PF coordinates: y upwards
    ax.set_title(title)
    ax.grid(False)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path
