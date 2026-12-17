"""Where SMEEP finds its plans and schemas, and where it writes results.

SMEEP runs two ways:

- From a clone of the repo (`./smeep ...`). Plans and schemas come from the
  repo's plans/ and schemas/, and results go under the repo's results/, ready
  for a pull request.
- Installed (`pipx install git+https://github.com/agentstatelabs/SMEEP`).
  Plans and schemas ship inside the package, and results go under results/ in
  the directory you run it from.
"""
from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
_REPO = PACKAGE_DIR.parent


def checkout() -> Path | None:
    """The repo root when running from a clone, else None."""
    if os.environ.get("SMEEP_INSTALLED_MODE"):  # lets tests act as an installed copy
        return None
    if (_REPO / "plans").is_dir() and (_REPO / "schemas").is_dir() and (_REPO / "smeep").is_file():
        return _REPO
    return None


def _data_dir() -> Path:
    return checkout() or PACKAGE_DIR / "data"


def plans_dir() -> Path:
    return _data_dir() / "plans"


def schemas_dir() -> Path:
    return _data_dir() / "schemas"


def results_parent() -> Path:
    """The directory that holds results/: the repo in a clone, else the current directory."""
    return checkout() or Path.cwd()
