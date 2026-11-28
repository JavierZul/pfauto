"""Connection to PowerFactory in engine mode (run from outside the GUI).

Inside the GUI (ComPython) it is not needed: `powerfactory.GetApplication()`
is enough, as in scripts/gui/.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pfauto import config


def connect(cfg: dict | None = None):
    """Start PowerFactory in engine mode and return the application object.

    It takes a licence: close the GUI first and, with a network licence, make
    sure the licence server is reachable (VPN or local network).
    """
    cfg = cfg or config.load()
    install_dir = Path(cfg["powerfactory"]["install_dir"])
    py_version = cfg["powerfactory"]["python_version"]
    module_dir = install_dir / "Python" / py_version

    current = f"{sys.version_info.major}.{sys.version_info.minor}"
    if current != py_version:
        raise RuntimeError(
            f"The powerfactory module is built for Python {py_version} and "
            f"Python {current} is running. Use a Python {py_version} interpreter."
        )
    if not module_dir.is_dir():
        raise FileNotFoundError(
            f"{module_dir} does not exist. Check install_dir in config/settings.toml."
        )

    if str(module_dir) not in sys.path:
        sys.path.append(str(module_dir))
    if hasattr(os, "add_dll_directory") and install_dir.is_dir():
        os.add_dll_directory(str(install_dir))

    import powerfactory  # deferred import: it needs the path above

    try:
        app = powerfactory.GetApplicationExt()
    except Exception as exc:
        raise RuntimeError(
            "Could not start PowerFactory in engine mode. Usual causes: no "
            "licence (licence server unreachable or all licences in use) or the "
            f"GUI is open and holds the licence. Detail: {exc}"
        ) from exc
    if app is None:
        raise RuntimeError("PowerFactory did not return the application object")
    return app
