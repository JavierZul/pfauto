"""Load flow (ComLdf)."""

from __future__ import annotations


def run_load_flow(app, iopt_net: int = 0):
    """Run the load flow of the active study case.

    iopt_net: 0 = balanced AC (positive sequence).
    Raises RuntimeError if it does not converge. Returns the ComLdf command.
    """
    ldf = app.GetFromStudyCase("ComLdf")
    ldf.iopt_net = iopt_net
    code = ldf.Execute()
    if code != 0:
        raise RuntimeError(f"The load flow did not converge (code {code})")
    return ldf
