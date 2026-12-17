"""Shared result-PR validator.

Used by `smeep submit` (locally, before opening a PR) and by the GitHub
Action (on every PR). Returns a list of Issue objects; empty list = pass.

Validations:
  1. Schema (against schemas/result.schema.json)
  2. Plan exists at the declared id+version in plans/
  3. Filename + path segments match the metadata
  4. UUID is not already present in any other result file
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None


@dataclass
class Issue:
    severity: str  # "error" or "warning"
    message: str

    def __str__(self) -> str:
        return f"[{self.severity}] {self.message}"


def _slug(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "-", s.lower())
    return re.sub(r"-+", "-", s).strip("-")


def _resolve_result_schema(result: dict, schemas_dir: Path) -> Path | None:
    """Pick the versioned result schema matching this result's schema_version."""
    ver = str(result.get("schema_version", "")).strip()
    if not ver:
        return None
    candidate = schemas_dir / f"result.schema.v{ver}.json"
    return candidate if candidate.exists() else None


def _validate_schema(result: dict, schemas_dir: Path) -> list[Issue]:
    try:
        import jsonschema
    except ImportError:
        return [Issue("warning", "jsonschema not installed; skipping schema check")]
    schema_path = _resolve_result_schema(result, schemas_dir)
    if schema_path is None:
        ver = result.get("schema_version", "<missing>")
        return [Issue("error", f"unknown result schema_version: {ver!r}")]
    try:
        schema = json.loads(schema_path.read_text())
        jsonschema.validate(result, schema)
        return []
    except jsonschema.ValidationError as e:
        path = "/".join(str(p) for p in e.absolute_path) or "<root>"
        return [Issue("error", f"schema {schema_path.name}: {path}: {e.message}")]
    except Exception as e:
        return [Issue("error", f"schema load failed: {e}")]


def _validate_plan_exists(result: dict, plans_dir: Path) -> list[Issue]:
    if yaml is None:
        return [Issue("warning", "PyYAML not installed; skipping plan-existence check")]
    pid = result["plan"]["id"]
    pver = str(result["plan"]["version"])
    candidate = plans_dir / f"{pid}.yaml"
    if not candidate.exists():
        return [Issue("error", f"plan {pid!r} not in plans/ — register the plan before submitting results")]
    try:
        plan = yaml.safe_load(candidate.read_text())
    except Exception as e:
        return [Issue("error", f"plan {candidate.name} failed to load: {e}")]
    declared = str(plan.get("plan", {}).get("version", ""))
    if declared != pver:
        return [Issue(
            "error",
            f"plan version mismatch: result says v{pver}, plans/{pid}.yaml is v{declared}",
        )]
    return []


def _validate_path(result_path: Path, result: dict, repo_root: Path) -> list[Issue]:
    """Filename + path segments must match result metadata."""
    try:
        rel = result_path.relative_to(repo_root / "results")
    except ValueError:
        return [Issue("error", f"result file must live under results/, got {result_path}")]

    parts = rel.parts
    if len(parts) != 5:
        return [Issue(
            "error",
            f"expected results/<plan>/v<ver>/<hw>/<model>/<file>.json — got {rel}",
        )]
    plan_seg, ver_seg, hw_seg, model_seg, fname = parts
    issues: list[Issue] = []

    if plan_seg != result["plan"]["id"]:
        issues.append(Issue("error", f"path plan {plan_seg!r} != metadata {result['plan']['id']!r}"))
    if ver_seg != f"v{result['plan']['version']}":
        issues.append(Issue("error", f"path version {ver_seg!r} != metadata v{result['plan']['version']}"))
    if hw_seg != result["hardware"]["fingerprint"]:
        issues.append(Issue("error", f"path hw {hw_seg!r} != metadata {result['hardware']['fingerprint']!r}"))
    if model_seg != _slug(result["model"]["id"]):
        issues.append(Issue("error", f"path model {model_seg!r} != slug({result['model']['id']!r})"))
    if not fname.endswith(".json"):
        issues.append(Issue("error", f"filename must end with .json, got {fname!r}"))
    short = result["result_id"].split("-")[0]
    if short not in fname:
        issues.append(Issue("error", f"filename {fname!r} must contain result_id short prefix {short!r}"))
    return issues


def _validate_uuid_unique(result_path: Path, result: dict, results_root: Path) -> list[Issue]:
    rid = result["result_id"]
    for existing in results_root.rglob("*.json"):
        if existing.resolve() == result_path.resolve():
            continue
        try:
            other = json.loads(existing.read_text())
        except Exception:
            continue
        if other.get("result_id") == rid:
            return [Issue("error", f"result_id {rid} already used by {existing.relative_to(results_root.parent)}")]
    return []


def validate(result_path: Path, repo_root: Path, plans_dir: Path | None = None,
             schemas_dir: Path | None = None) -> list[Issue]:
    """Top-level validator. Pass a single result.json and the directory that
    holds results/ (the repo root in a clone). Plans and schemas default to
    the ones beside results/."""
    try:
        result = json.loads(result_path.read_text())
    except Exception as e:
        return [Issue("error", f"cannot read JSON: {e}")]

    issues: list[Issue] = []
    issues += _validate_schema(result, schemas_dir or repo_root / "schemas")
    issues += _validate_plan_exists(result, plans_dir or repo_root / "plans")
    issues += _validate_path(result_path, result, repo_root)
    issues += _validate_uuid_unique(result_path, result, repo_root / "results")
    return issues


def render_metadata_comment(result: dict) -> str:
    """Markdown comment body the GitHub Action posts on PRs."""
    s = result["summary"]
    hw = result["hardware"]
    md = result["model"]
    rt = result["runtime"]
    endpoint = rt.get("endpoint") or rt.get("host", "")
    return (
        f"### SMEEP result: `{result['plan']['id']}` v{result['plan']['version']}\n\n"
        f"| Field | Value |\n"
        f"|---|---|\n"
        f"| Model | `{md['id']}`"
        + (f" ({md.get('quantization','')})" if md.get('quantization') else '')
        + " |\n"
        f"| Hardware | `{hw['fingerprint']}` |\n"
        f"| Board | {hw.get('board','—')} |\n"
        f"| GPU / accel | {hw.get('gpu','—')} / {hw.get('accelerator','—')} |\n"
        f"| Runtime | `{rt['name']} {rt.get('version','')}`"
        + (f" @ {endpoint}" if endpoint else "")
        + " |\n"
        f"| Score | **{s['score']}** "
        f"({s['passes']} pass · {s['fails']} fail · {s.get('errors',0)} err · {s['skips']} skip) |\n"
        f"| By tier | {', '.join(f'T{k}:{v}' for k,v in s.get('by_tier',{}).items()) or '—'} |\n"
        f"| SMEEP version | `{result['smeep_version']}` |\n"
    )


# ── CLI entry: used by the GitHub Action ──────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys
    p = argparse.ArgumentParser(prog="smeep-validate",
                                description="Validate one or more SMEEP result files.")
    p.add_argument("paths", nargs="+", help="Result JSON path(s)")
    p.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent),
                   help="SMEEP repo root (default: auto)")
    p.add_argument("--emit-comment", action="store_true",
                   help="Print a metadata Markdown comment for each PASS result")
    args = p.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    any_errors = False
    for raw in args.paths:
        path = Path(raw).resolve()
        print(f"\n── {path.relative_to(repo_root) if path.is_relative_to(repo_root) else path} ──")
        issues = validate(path, repo_root)
        errors = [i for i in issues if i.severity == "error"]
        for i in issues:
            print(i)
        if errors:
            any_errors = True
            print(f"❌ {len(errors)} error(s)")
        else:
            print("✓ OK")
            if args.emit_comment:
                try:
                    result = json.loads(path.read_text())
                    print()
                    print(render_metadata_comment(result))
                except Exception as e:
                    print(f"(comment render failed: {e})")
    return 1 if any_errors else 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
