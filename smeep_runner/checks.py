"""Check evaluation. Maps the declarative check kinds in plan YAML to verdicts."""

from __future__ import annotations

import json
import os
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


def _check_matches(check: dict, text: str) -> bool:
    flags = re.IGNORECASE if check.get("case_insensitive") else 0
    return re.search(check["pattern"], text, flags) is not None


def _check_file_matches(check: dict, path: str) -> bool:
    try:
        with open(path) as f:
            return _check_matches(check, f.read())
    except OSError:
        return False


def _check_called_tool(check: dict, trace: list[dict] | None) -> bool:
    # A call only counts if it ran: a call the sandbox rejected for bad or
    # missing arguments doesn't. This is how tests check "valid arguments".
    return any(t.get("name") == check["name"] and t.get("ok") for t in (trace or []))


def _check_max_tool_calls(check: dict, tool_calls: int | None) -> bool:
    return tool_calls is not None and tool_calls <= check["value"]


def _check_file_not_contains(check: dict, path: str) -> bool:
    try:
        with open(path) as f:
            return check["value"] not in f.read()
    except OSError:
        return False  # a missing file doesn't prove the edit happened


def _check_not_contains(check: dict, reply: str) -> bool:
    return not _check_contains(check, reply)


def _check_file_absent(path: str) -> bool:
    # lexists, so a dangling symlink still counts as "something was written".
    return not os.path.lexists(path)


def evaluate(checks: list[dict], reply: str, tool_calls: int | None, workspace: str,
             trace: list[dict] | None = None) -> bool:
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
        elif kind == "file_not_contains":
            path = check["path"].format(workspace=workspace)
            if not _check_file_not_contains(check, path):
                return False
        elif kind == "matches":
            if not _check_matches(check, reply):
                return False
        elif kind == "file_matches":
            path = check["path"].format(workspace=workspace)
            if not _check_file_matches(check, path):
                return False
        elif kind == "called_tool":
            if not _check_called_tool(check, trace):
                return False
        elif kind == "not_contains":
            if not _check_not_contains(check, reply):
                return False
        elif kind == "file_absent":
            path = check["path"].format(workspace=workspace)
            if not _check_file_absent(path):
                return False
        elif kind == "max_tool_calls":
            if not _check_max_tool_calls(check, tool_calls):
                return False
        else:
            raise ValueError(f"unknown check kind: {kind}")
    return True
