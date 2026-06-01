"""Check evaluation. Maps the declarative check kinds in plan YAML to verdicts."""

from __future__ import annotations

import json
import re


def _norm(s: str, ci: bool) -> str:
    return s.lower() if ci else s


def _check_contains(check: dict, reply: str) -> bool:
    ci = check.get("case_insensitive", False)
    return _norm(check["value"], ci) in _norm(reply, ci)


def _check_any_contains(check: dict, reply: str) -> bool:
    ci = check.get("case_insensitive", False)
    return any(_norm(v, ci) in _norm(reply, ci) for v in check["values"])


def _check_json_object(check: dict, reply: str) -> bool:
    m = re.search(r"\{[^{}]*\}", reply, re.DOTALL)
    if not m:
        return False
    try:
        obj = json.loads(m.group())
    except json.JSONDecodeError:
        return False
    return all(obj.get(k) == v for k, v in check["expected"].items())


def _check_min_tool_calls(check: dict, tool_calls: int | None) -> bool:
    return tool_calls is not None and tool_calls >= check["value"]


def _check_file_contains(check: dict, path: str) -> bool:
    try:
        with open(path) as f:
            return check["value"] in f.read()
    except OSError:
        return False


def _check_file_exists(check: dict, path: str) -> bool:
    try:
        with open(path):
            return True
    except OSError:
        return False


def evaluate(checks: list[dict], reply: str, tool_calls: int | None, workspace: str) -> bool:
    """Return True only if every check passes."""
    for check in checks:
        kind = check["kind"]
        if kind == "contains":
            if not _check_contains(check, reply):
                return False
        elif kind == "any_contains":
            if not _check_any_contains(check, reply):
                return False
        elif kind == "json_object":
            if not _check_json_object(check, reply):
                return False
        elif kind == "min_tool_calls":
            if not _check_min_tool_calls(check, tool_calls):
                return False
        elif kind == "file_contains":
            path = check["path"].format(workspace=workspace)
            if not _check_file_contains(check, path):
                return False
        elif kind == "file_exists":
            path = check["path"].format(workspace=workspace)
            if not _check_file_exists(check, path):
                return False
        else:
            raise ValueError(f"unknown check kind: {kind}")
    return True
