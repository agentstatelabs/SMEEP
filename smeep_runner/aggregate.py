"""Collect every published result into one JSON file for the site.

`smeep aggregate` (from a clone) walks results/<plan>/v<ver>/<hw>/<model>/*.json, keeps the
files that pass the schema and path checks, and writes one document holding the
plans and every run. The site's results page reads it; nothing else does, so
its shape can change with the page.

Results from an older plan version are kept and marked, not dropped: they
stay valid evidence, just not comparable with the current version.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import validator

FORMAT = 1


def _plan_summary(path: Path) -> dict | None:
    import yaml

    try:
        doc = yaml.safe_load(path.read_text())
        meta = doc["plan"]
        return {
            "id": meta["id"],
            "version": str(meta["version"]),
            "title": meta.get("title", meta["id"]),
            "description": (meta.get("description") or "").strip(),
            "backends": (meta.get("requires") or {}).get("backends", []),
            "tests": [
                {"id": t["id"], "tier": t.get("tier"), "name": t.get("name", t["id"]),
                 "mode": t["mode"]}
                for t in doc["tests"]
            ],
        }
    except Exception:
        return None


def _run_entry(result: dict, rel: str, current_version: str | None) -> dict:
    sub = result.get("submitter") or {}
    return {
        "path": rel,
        "result_id": result["result_id"],
        "submitted_at": result["submitted_at"],
        "plan": result["plan"]["id"],
        "plan_version": str(result["plan"]["version"]),
        "current": current_version is not None and str(result["plan"]["version"]) == current_version,
        "model": result["model"],
        "hardware": result["hardware"],
        "runtime": {k: v for k, v in result["runtime"].items() if k != "endpoint"},
        "submitter": {k: sub[k] for k in ("name", "github", "notes") if k in sub},
        "smeep_version": result.get("smeep_version", ""),
        "resources": result.get("resources") or {},
        "summary": result["summary"],
        "runs": result["runs"],
    }


def collect(repo_root: Path) -> tuple[dict, list[str]]:
    """Return (document, problems). Problems name files that were left out."""
    plans = {}
    for f in sorted((repo_root / "plans").glob("*.yaml")):
        p = _plan_summary(f)
        if p:
            plans[p["id"]] = p

    results_root = repo_root / "results"
    schemas = repo_root / "schemas"
    runs, problems = [], []
    for f in sorted(results_root.glob("*/v*/*/*/*.json")):
        rel = f.relative_to(repo_root).as_posix()
        try:
            result = json.loads(f.read_text())
        except Exception as e:
            problems.append(f"{rel}: cannot read JSON: {e}")
            continue
        issues = validator._validate_schema(result, schemas) + validator._validate_path(f, result, repo_root)
        errors = [i.message for i in issues if i.severity == "error"]
        if errors:
            problems.append(f"{rel}: {errors[0]}")
            continue
        plan = plans.get(result["plan"]["id"])
        runs.append(_run_entry(result, rel, plan["version"] if plan else None))

    runs.sort(key=lambda r: r["submitted_at"], reverse=True)
    doc = {
        "format": FORMAT,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "plans": plans,
        "runs": runs,
    }
    return doc, problems


def write(repo_root: Path, out: Path) -> tuple[int, list[str]]:
    doc, problems = collect(repo_root)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False))
    return len(doc["runs"]), problems
