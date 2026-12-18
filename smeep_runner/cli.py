"""smeep — run a plan against a model and emit a schema-conforming result."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

try:
    import yaml
except ImportError:
    sys.stderr.write(
        "smeep: PyYAML is required.  pip install PyYAML\n"
    )
    sys.exit(2)

from . import __version__, backends, checks, hardware, openai_api, paths, tools, validator

UPSTREAM = "agentstatelabs/SMEEP"
DEFAULT_WORKSPACE = os.environ.get("SMEEP_WORKSPACE", "/tmp/smeep-workspace")
TEST_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_TRACE_IN_RESULT = 20


# ── Plan loading ──────────────────────────────────────────────────────────────


def load_plan(plan_arg: str) -> tuple[dict, Path]:
    """Resolve a plan reference. Accepts a path or a registered plan id."""
    p = Path(plan_arg)
    if not p.exists():
        candidate = paths.plans_dir() / f"{plan_arg}.yaml"
        if candidate.exists():
            p = candidate
        else:
            raise FileNotFoundError(f"plan not found: {plan_arg}")
    with open(p) as f:
        plan = yaml.safe_load(f)
    if plan.get("schema_version") != "1":
        raise ValueError(f"unsupported plan schema_version: {plan.get('schema_version')}")
    return plan, p


# ── smeep version (git SHA when available) ────────────────────────────────────


def smeep_version() -> str:
    """The commit when running from a clone, else the release."""
    root = paths.checkout()
    if root is None:
        return f"v{__version__}"
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--short=8", "HEAD"],
            cwd=root, capture_output=True, text=True, timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip():
            return f"git:{r.stdout.strip()}"
    except Exception:
        pass
    return f"v{__version__}"


# ── Cleanup helper ────────────────────────────────────────────────────────────


def cleanup_paths(paths: list[str], workspace: str) -> None:
    for raw in paths:
        try:
            os.remove(raw.format(workspace=workspace))
        except (OSError, KeyError):
            pass


# ── Path emission ─────────────────────────────────────────────────────────────


def _slug(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "-", s.lower())
    return re.sub(r"-+", "-", s).strip("-")


def canonical_result_path(result: dict, root: Path) -> Path:
    plan_id = result["plan"]["id"]
    plan_ver = f"v{result['plan']['version']}"
    fp = result["hardware"]["fingerprint"]
    model = _slug(result["model"]["id"])
    date = result["submitted_at"][:10]
    submitter = _slug((result.get("submitter") or {}).get("github") or
                      (result.get("submitter") or {}).get("name") or "anon")
    short = result["result_id"].split("-")[0]
    fname = f"{date}-{submitter}-{short}.json"
    return root / "results" / plan_id / plan_ver / fp / model / fname


# ── Sandbox for mode=tools ────────────────────────────────────────────────────


def prepare_sandbox(test: dict, workspace: str) -> str:
    """A fresh directory for one test, seeded with the plan's setup files.

    Each tools-mode test starts from exactly the files the plan declares, so two
    people running the same plan give the model the same workspace.
    """
    if not TEST_ID.match(test["id"]):
        raise ValueError(f"unsafe test id: {test['id']!r}")
    path = os.path.join(workspace, test["id"])
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    box = tools.Sandbox(path)
    for name, content in (test.get("setup") or {}).get("files", {}).items():
        box.write_file(name, content)
    return path


# ── Hardware ──────────────────────────────────────────────────────────────────

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
FINGERPRINT = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def is_local(host: str) -> bool:
    name = (urlsplit(host if "//" in host else f"http://{host}").hostname or "").lower()
    return name in LOCAL_HOSTS or name.endswith(".localhost")


NOT_RUNNING_HERE = """\
smeep: the server at {host} answered, but no process on this machine is running {model}.
It is probably passing requests to another machine (an SSH tunnel or a proxy), and the
results would say they ran on this machine ({fingerprint}) when they didn't.

Either run SMEEP on the machine that runs the model, or run `smeep hardware > hw.json`
there and pass --hardware-file hw.json here.

If the model does run on this machine, in a container or VM SMEEP can't see into,
run `smeep hardware > hw.json` here and pass --hardware-file hw.json.
"""


def resolve_hardware(args: argparse.Namespace) -> hardware.Hardware:
    """The hardware the model runs on -- which isn't this machine when --host is remote.

    Detection only sees the machine SMEEP runs on. Against a remote Ollama that
    would publish the laptop's specs under the board's results, so a remote run
    has to say what the hardware is.
    """
    if args.hardware_file:
        data = json.loads(Path(args.hardware_file).read_text())
        if not isinstance(data, dict):
            raise ValueError(f"{args.hardware_file}: expected the output of smeep hardware")
        fields = {k: data[k] for k in hardware.Hardware.__dataclass_fields__ if k in data}
        if not FINGERPRINT.match(str(fields.get("fingerprint", ""))):
            raise ValueError(f"{args.hardware_file}: no valid 'fingerprint' "
                             "(expected the output of smeep hardware)")
        hw = hardware.Hardware(**fields)
        hw.source = "file"
    elif getattr(args, "api", "ollama") == "openai":
        if not args.hardware_id:
            raise ValueError(
                "with --api openai SMEEP can't tell which machine runs the model: the API "
                "doesn't say, and the server may forward elsewhere. Run `smeep hardware > "
                "hw.json` on the machine that runs the model (this one, if it does) and pass "
                "--hardware-file hw.json.")
        hw = hardware.Hardware(fingerprint=args.hardware_id, source="id")
    elif not is_local(args.host):
        if not args.hardware_id:
            raise ValueError(
                f"{args.host} is another machine, and SMEEP can only detect the hardware "
                "it runs on. Either run SMEEP on that machine, or run `smeep hardware > "
                "hw.json` there and pass --hardware-file hw.json here.")
        hw = hardware.Hardware(fingerprint=args.hardware_id, source="id")
    else:
        hw = hardware.detect()
        hw.source = "detected"  # confirmed once the model is loaded: see cmd_run
    if args.hardware_id:
        hw.fingerprint = args.hardware_id
    if not FINGERPRINT.match(hw.fingerprint):
        raise ValueError(f"invalid hardware fingerprint: {hw.fingerprint!r} "
                         "(lowercase letters, digits and dashes)")
    return hw


# ── Run a single test ─────────────────────────────────────────────────────────


def run_test(test: dict, model: str, host: str, workspace: str,
             default_timeout: int, options: dict | None = None,
             system: str | None = None, api: str = "ollama") -> dict:
    timeout = test.get("timeout_seconds", default_timeout)
    mode = test["mode"]
    if mode == "tools":
        return run_tools_test(test, model, host, workspace, timeout, options, system, api)
    if mode == "infer":
        prompt = test["prompt"].replace("{workspace}", workspace)
        cleanup_paths(test.get("cleanup", []), workspace)
        return run_infer_test(test, model, host, workspace, timeout, options, prompt, api)
    return {
        "test_id": test["id"],
        "status": "ERR",
        "duration_ms": 0,
        "tool_calls": None,
        "reply_preview": "",
        "error": f"unknown mode: {mode}",
    }


def _median(values: list):
    values = sorted(values)
    n = len(values)
    if not n:
        return None
    mid = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
    return round(mid, 1) if isinstance(mid, float) else mid


def run_infer_test(test: dict, model: str, host: str, workspace: str, timeout: int,
                   options: dict | None, prompt: str, api: str = "ollama") -> dict:
    """One prompt, no tools. With `repeat: N` the prompt runs N times and the
    test passes only if every attempt does; timings are the median. Each
    attempt starts with its own first line so Ollama's prompt cache can't
    serve an earlier attempt's work and inflate the prompt rate."""
    repeat = test.get("repeat", 1)
    attempts = []
    for k in range(repeat):
        p = prompt if repeat == 1 else f"Request {k + 1} of {repeat}.\n{prompt}"
        infer = openai_api.run_infer if api == "openai" else backends.run_infer
        text, _, ms, err, metrics = infer(
            host, model, p, timeout, options, test.get("format"))
        attempts.append((text, ms, err, metrics))
        if err:
            break

    text, _, err, _ = attempts[0]
    out = {
        "test_id": test["id"],
        "duration_ms": int(_median([a[1] for a in attempts])),
        "tool_calls": None,
        "reply_preview": (text or "")[:300],
    }
    measured = [a[3] for a in attempts if a[3]]
    if measured:
        keys = [k for k in ("prompt_tokens", "prompt_cached_tokens", "prompt_per_s",
                            "gen_tokens", "gen_per_s")
                if all(k in m for m in measured)]
        if keys:
            out["metrics"] = {k: (int(_median([m[k] for m in measured])) if k.endswith("tokens")
                                  else _median([m[k] for m in measured])) for k in keys}
            if repeat > 1:
                out["metrics"]["attempts"] = len(measured)

    failed = next((a for a in attempts if a[2]), None)
    if failed:
        err = failed[2]
        if err == "LENGTH":
            ctx = (options or {}).get("num_ctx", "the server default")
            return {**out, "status": "FAIL", "error": f"ran out of context ({ctx} tokens) before answering"}
        return {**out, "status": "TIMEOUT" if "TIMEOUT" in err else "ERR", "error": err}
    try:
        passed = all(checks.evaluate(test["checks"], a[0] or "", None, workspace) for a in attempts)
    except Exception as e:
        return {**out, "status": "ERR", "error": f"check failed: {e}"}
    if not passed and repeat > 1:
        bad = next(i for i, a in enumerate(attempts)
                   if not checks.evaluate(test["checks"], a[0] or "", None, workspace))
        out["reply_preview"] = (attempts[bad][0] or "")[:300]
        return {**out, "status": "FAIL", "error": f"attempt {bad + 1} of {repeat} failed"}
    return {**out, "status": "PASS" if passed else "FAIL", "error": None}


def run_tools_test(test: dict, model: str, host: str, workspace: str,
                   timeout: int, options: dict | None, system: str | None,
                   api: str = "ollama") -> dict:
    sandbox_dir = prepare_sandbox(test, workspace)
    # The model only ever sees paths relative to its sandbox, so the host's
    # directory layout can't end up in a reply that gets published.
    prompt = test["prompt"].replace("{workspace}", ".")
    max_turns = test.get("max_turns", 8)

    run_tools = openai_api.run_tools if api == "openai" else backends.run_tools
    text, tool_calls, ms, err, trace = run_tools(
        host, model, prompt, tools.Sandbox(sandbox_dir), test.get("tools"),
        timeout, max_turns=max_turns, options=options, system=system,
    )
    out = {
        "test_id": test["id"],
        "duration_ms": ms,
        "tool_calls": tool_calls,
        "reply_preview": (text or "")[:300],
        "tool_trace": trace[:MAX_TRACE_IN_RESULT],
    }

    if err == "MAX_TURNS":
        return {**out, "status": "FAIL", "error": f"still calling tools after {max_turns} turns"}
    if err == "LENGTH":
        ctx = (options or {}).get("num_ctx", "the server default")
        return {**out, "status": "FAIL", "error": f"ran out of context ({ctx} tokens) before answering"}
    if err:
        return {**out, "status": "TIMEOUT" if "TIMEOUT" in err else "ERR", "error": err}
    try:
        passed = checks.evaluate(test["checks"], text or "", tool_calls, sandbox_dir, trace)
    except Exception as e:
        return {**out, "status": "ERR", "error": f"check failed: {e}"}
    return {**out, "status": "PASS" if passed else "FAIL", "error": None}


# ── Summary ───────────────────────────────────────────────────────────────────


def build_summary(runs: list[dict], tests: list[dict]) -> dict:
    by_status = defaultdict(int)
    for r in runs:
        by_status[r["status"]] += 1
    eligible = sum(1 for r in runs if r["status"] != "SKIP")

    tier_by_id = {t["id"]: t.get("tier") for t in tests}
    by_tier: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [pass, eligible]
    for r in runs:
        tier = tier_by_id.get(r["test_id"])
        if tier is None or r["status"] == "SKIP":
            continue
        by_tier[str(tier)][1] += 1
        if r["status"] == "PASS":
            by_tier[str(tier)][0] += 1

    speed = {}
    gen = [r["metrics"]["gen_per_s"] for r in runs
           if (r.get("metrics") or {}).get("gen_tokens", 0) >= 32]
    if gen:
        speed["gen_per_s"] = _median(gen)
    # Prompt rates from short prompts are mostly overhead; only count real ones.
    pre = [r["metrics"]["prompt_per_s"] for r in runs
           if (r.get("metrics") or {}).get("prompt_tokens", 0) >= 256]
    if pre:
        speed["prompt_per_s"] = _median(pre)

    return {
        **({"speed": speed} if speed else {}),
        "passes": by_status["PASS"],
        "fails": by_status["FAIL"],
        "errors": by_status["ERR"] + by_status["LOAD_FAIL"],
        "skips": by_status["SKIP"],
        "eligible": eligible,
        "score": f"{by_status['PASS']}/{eligible}" if eligible else "0/0",
        "by_tier": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_tier.items())},
    }


# ── Commands ──────────────────────────────────────────────────────────────────


def _setup_ollama(args: argparse.Namespace, hw: hardware.Hardware, options: dict | None):
    """Load the model cold through Ollama's API and record what it says about
    it. Returns (resources, model_info, runtime), or None after an error."""
    ok, msg = backends.ollama_ping(args.host)
    if not ok:
        sys.stderr.write(f"smeep: Ollama unreachable at {args.host}: {msg}\n")
        if "404" in msg:
            sys.stderr.write("smeep: if this is an OpenAI-compatible server, add --api openai\n")
        return None
    print(f"✓ Ollama reachable at {args.host} ({msg})")

    print(f"• Loading model {args.model}...", flush=True)
    # Start cold, so load_seconds measures a load from disk every time.
    backends.ollama_unload(args.host, args.model)
    loaded, load_s, load_err = backends.ollama_preload(args.host, args.model,
                                                       timeout=args.preload_timeout,
                                                       num_ctx=(options or {}).get("num_ctx"))
    if not loaded:
        sys.stderr.write(f"smeep: model {args.model} failed to load in {load_s:.0f}s: {load_err}\n")
        if "not found" in (load_err or ""):
            sys.stderr.write(f"smeep: pull it first with: ollama pull {args.model}\n")
        return None
    print(f"✓ {args.model} loaded in {load_s:.0f}s")
    resources = {"load_seconds": round(load_s, 1), **backends.ollama_resources(args.host, args.model)}
    model_info = backends.ollama_model_info(args.host, args.model)
    if model_info:
        print("• model build: " + ", ".join(f"{k} {v}" for k, v in model_info.items()))

    if hw.source == "detected":
        blobs = backends.ollama_model_blobs(args.host, args.model)
        if not hardware.model_runs_here(args.model, blobs):
            backends.ollama_unload(args.host, args.model)
            sys.stderr.write(NOT_RUNNING_HERE.format(host=args.host, model=args.model,
                                                     fingerprint=hw.fingerprint))
            return None
        print(f"✓ {args.model} is running on this machine")
    # The endpoint isn't recorded: it's usually a private hostname, and the
    # hardware block already says where the model ran.
    return resources, model_info, {"name": "ollama", "version": backends.ollama_version(args.host)}


def _setup_openai(args: argparse.Namespace, hw: hardware.Hardware, options: dict | None):
    """Check an OpenAI-compatible server lists the model and warm it up. The
    API says nothing about load time, memory or the build, so none is recorded."""
    base = openai_api.base_url(args.host)
    ids, err = openai_api.models(args.host)
    if ids is None:
        sys.stderr.write(f"smeep: no OpenAI-compatible API at {base}: {err}\n")
        return None
    print(f"✓ OpenAI-compatible API at {base} ({len(ids)} models available)")
    if ids and args.model not in ids:
        shown = ", ".join(ids[:8]) + (" …" if len(ids) > 8 else "")
        sys.stderr.write(f"smeep: {args.model} isn't among the server's models: {shown}\n")
        return None
    if "num_ctx" in (options or {}):
        print(f"• the plan's context window ({options['num_ctx']} tokens) is the server's "
              "setting over this API; SMEEP can't set it")

    print(f"• Warming up {args.model}...", flush=True)
    ok, secs, err = openai_api.warm_up(args.host, args.model, args.preload_timeout)
    if not ok:
        sys.stderr.write(f"smeep: {args.model} didn't answer in {secs:.0f}s: {err}\n")
        return None
    print(f"✓ {args.model} answered in {secs:.1f}s")
    # As with Ollama, the endpoint isn't recorded: it's usually a private hostname.
    return {}, {}, {"name": "openai-compatible"}


def cmd_run(args: argparse.Namespace) -> int:
    plan, plan_path = load_plan(args.plan)
    try:
        hw = resolve_hardware(args)
    except (OSError, ValueError) as e:
        sys.stderr.write(f"smeep: {e}\n")
        return 1
    defaults = plan["plan"].get("defaults", {})
    default_timeout = defaults.get("timeout_seconds", 90)
    options = defaults.get("options")
    system = defaults.get("system_prompt")

    os.makedirs(args.workspace, exist_ok=True)
    setup = _setup_openai if args.api == "openai" else _setup_ollama
    ready = setup(args, hw, options)
    if ready is None:
        return 1
    resources, model_info, runtime_block = ready
    print(f"• hardware fingerprint: {hw.fingerprint}")

    # Read before the tests: a board busy with a model can be slow to answer
    # even `git rev-parse`, and the version would fall back to the release.
    version = smeep_version()
    submitted_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result_id = str(uuid.uuid4())

    runs = []
    for test in plan["tests"]:
        print(f"  → {test['id']}  ({test['mode']})", end="", flush=True)
        r = run_test(test, args.model, args.host, args.workspace,
                     default_timeout, options, system, args.api)
        cleanup_paths(test.get("cleanup", []), args.workspace)
        runs.append(r)
        line = f"  {r['status']}  ({r['duration_ms']} ms)"
        if r["status"] in ("ERR", "TIMEOUT", "FAIL") and r.get("error") not in (None, r["status"]):
            line += f"  {r['error'][:200]}"
        print(line)

    if args.api == "ollama":
        backends.ollama_unload(args.host, args.model)

    result = {
        "schema_version": "2",
        "result_id": result_id,
        "submitted_at": submitted_at,
        "plan": {
            "id": plan["plan"]["id"],
            "version": str(plan["plan"]["version"]),
        },
        "submitter": {} if not (args.submitter or args.github) else {
            **({"name": args.submitter} if args.submitter else {}),
            **({"github": args.github} if args.github else {}),
        },
        "hardware": hw.to_dict(),
        "runtime": runtime_block,
        "model": {
            "id": args.model,
            **model_info,
            **({"quantization": args.quantization} if args.quantization else {}),
        },
        "smeep_version": version,
        "runs": runs,
        **({"resources": resources} if resources else {}),
        "summary": build_summary(runs, plan["tests"]),
    }

    if args.out:
        out_path = Path(args.out)
    else:
        out_path = canonical_result_path(result, paths.results_parent())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(result, f, indent=2)

    print()
    print(f"Score: {result['summary']['score']}  by tier: {result['summary']['by_tier']}")
    sp = result["summary"].get("speed") or {}
    mem = resources.get("memory_mb")
    speed = (([f"load {resources['load_seconds']} s"] if "load_seconds" in resources else [])
             + ([f"{mem} MB"] if mem else [])
             + ([f"generation {sp['gen_per_s']} tok/s"] if "gen_per_s" in sp else [])
             + ([f"prompt {sp['prompt_per_s']} tok/s"] if "prompt_per_s" in sp else []))
    if speed:
        print("Speed: " + ", ".join(speed))
    print(f"Result → {out_path}")
    return 0


def cmd_aggregate(args: argparse.Namespace) -> int:
    from . import aggregate

    root = paths.checkout()
    if root is None:
        sys.stderr.write("smeep: aggregate builds the site from a clone of the repo; run it there.\n")
        return 1
    out = Path(args.out) if args.out else root / "site" / "data" / "results.json"
    count, problems = aggregate.write(root, out)
    for p in problems:
        print(f"skipped  {p}")
    print(f"{count} result(s) → {out}")
    return 1 if problems and args.strict else 0


def cmd_hardware(_: argparse.Namespace) -> int:
    print(json.dumps(hardware.detect().to_dict(), indent=2))
    return 0


def _results_parent_of(path: Path) -> Path | None:
    """The directory holding the results/ folder this file sits in."""
    for p in path.parents:
        if p.name == "results":
            return p.parent
    return None


def submit_steps(result: dict, src: Path, rel: Path, repo: str, work: Path,
                 fork: bool, login: str) -> list[tuple[str, list[str] | None, Path | None]]:
    """What `smeep submit` does, in order: (what, command, where). A step
    with no command is the copy of the result into the clone.

    It works in a fresh shallow clone, so it never touches a checkout you
    are working in. Without push access it pushes to your fork."""
    short = result["result_id"].split("-")[0]
    branch = f"result/{result['plan']['id']}-{short}"
    title = (f"Result: {result['plan']['id']} v{result['plan']['version']} · "
             f"{result['model']['id']} on {result['hardware']['fingerprint']} "
             f"({result['summary']['score']})")
    body = validator.render_metadata_comment(result)
    remote = "fork" if fork else "origin"
    head = f"{login}:{branch}" if fork else branch
    steps: list[tuple[str, list[str] | None, Path | None]] = [
        (f"Clone {repo}", ["gh", "repo", "clone", repo, str(work), "--", "--depth", "1"], None),
    ]
    if fork:
        steps.append(("Fork it to your account (or reuse your fork)",
                      ["gh", "repo", "fork", "--remote", "--remote-name", "fork"], work))
    steps += [
        (f"Create branch {branch}", ["git", "checkout", "-b", branch], work),
        (f"Copy the result to {rel.as_posix()}", None, None),
        ("Commit it", ["git", "add", rel.as_posix()], work),
        ("", ["git", "commit", "-m", title], work),
        ("Push the branch", ["git", "push", "-u", remote, branch], work),
        ("Open the pull request", ["gh", "pr", "create", "--repo", repo, "--base", "main",
                                   "--head", head, "--title", title, "--body", body], work),
    ]
    return steps


def cmd_submit(args: argparse.Namespace) -> int:
    """Validate a result file, confirm its metadata, and open a pull request with gh."""
    import tempfile

    path = Path(args.result).resolve()
    if not path.exists():
        sys.stderr.write(f"smeep: not found: {path}\n")
        return 1
    root = _results_parent_of(path)
    if root is None:
        sys.stderr.write(
            "smeep: a result must sit in its results/<plan>/v<version>/<hardware>/<model>/ folder.\n"
            "       Run the plan again without --out, or move the file there.\n")
        return 1

    issues = validator.validate(path, root, paths.plans_dir(), paths.schemas_dir())
    errors = [i for i in issues if i.severity == "error"]
    for i in issues:
        print(i)
    if errors:
        sys.stderr.write(f"\nsmeep: {len(errors)} validation error(s); fix before submitting.\n")
        return 1

    try:
        result = json.loads(path.read_text())
    except Exception as e:
        sys.stderr.write(f"smeep: cannot read result JSON: {e}\n")
        return 1

    print()
    print(validator.render_metadata_comment(result))
    rel = path.relative_to(root)

    if not shutil.which("gh") and not args.dry_run:
        print()
        print("The GitHub CLI (gh) isn't installed. To submit by hand:")
        print(f"  1. Fork {args.repo} on GitHub.")
        print(f"  2. Add this file at the same path in your fork: {rel.as_posix()}")
        print("  3. Open a pull request with the table above as its description.")
        return 0

    if args.dry_run:
        login, fork = "<your-github-login>", True
    else:
        r = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True)
        login = r.stdout.strip()
        if r.returncode != 0 or not login:
            sys.stderr.write("smeep: gh isn't signed in. Run `gh auth login`, then try again.\n")
            return 1
        fork = login.lower() != args.repo.split("/")[0].lower()

    work = Path(tempfile.mkdtemp(prefix="smeep-submit-")) / "repo"
    steps = submit_steps(result, path, rel, args.repo, work, fork, login)

    if args.dry_run:
        print("\nsmeep submit would:")
        for what, cmd, _ in steps:
            if what:
                print(f"  • {what}")
        return 0

    if not args.yes:
        try:
            confirm = input("Submit this result? [y/N] ").strip().lower()
        except EOFError:
            confirm = ""
        if confirm not in ("y", "yes"):
            print("Aborted.")
            return 1

    for what, cmd, where in steps:
        if what:
            print(f"• {what}…")
        if cmd is None:
            dest = work / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
            continue
        if subprocess.run(cmd, cwd=where).returncode != 0:
            sys.stderr.write(f"smeep: `{' '.join(cmd[:3])}` failed. The clone is at {work}.\n")
            return 1
    shutil.rmtree(work.parent, ignore_errors=True)
    return 0


def cmd_plans(_: argparse.Namespace) -> int:
    from .aggregate import _plan_summary

    rows = [p for p in (_plan_summary(f) for f in sorted(paths.plans_dir().glob("*.yaml"))) if p]
    width = max((len(p["id"]) for p in rows), default=0)
    for p in rows:
        print(f"{p['id']:<{width}}  v{p['version']}  {len(p['tests']):>2} tests  {p['title']}")
    print(f"\nRun one with: smeep run <plan> --model <ollama model>")
    return 0


def cmd_version(_: argparse.Namespace) -> int:
    print(smeep_version())
    return 0


# ── Entry point ───────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="smeep",
        description="Small Model Evaluation and Experimentation Platform — plan runner.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pr = sub.add_parser("run", help="Run a plan against a model")
    pr.add_argument("plan", help="Plan id (e.g. tool-ladder) or path to YAML")
    pr.add_argument("--model", required=True, help="Model id, e.g. granite4.1:8b")
    pr.add_argument("--host", default="http://localhost:11434/v1",
                    help="Server URL (default: http://localhost:11434/v1)")
    pr.add_argument("--api", choices=["ollama", "openai"], default="ollama",
                    help="ollama: Ollama's own API, which reports load time, memory and the "
                         "model build (default). openai: an OpenAI-compatible server "
                         "(vLLM, llama.cpp, LM Studio, a proxy); needs --hardware-file. "
                         f"A key, if the server wants one, goes in ${openai_api.API_KEY_ENV}.")
    pr.add_argument("--workspace", default=DEFAULT_WORKSPACE,
                    help=f"Agent workspace directory (default: {DEFAULT_WORKSPACE})")
    pr.add_argument("--out", help="Output path (default: canonical results/ layout)")
    pr.add_argument("--hardware-id", help="Override detected hardware fingerprint")
    pr.add_argument("--hardware-file", metavar="JSON",
                    help="Hardware of a remote --host: the output of `smeep hardware` run there")
    pr.add_argument("--quantization", help="Quantization tag (e.g. Q4_K_M)")
    pr.add_argument("--submitter", help="Submitter name")
    pr.add_argument("--github", help="Submitter GitHub handle")
    pr.add_argument("--preload-timeout", type=int, default=300)
    pr.set_defaults(func=cmd_run)

    ph = sub.add_parser("hardware", help="Print detected hardware fingerprint")
    ph.set_defaults(func=cmd_hardware)

    ps = sub.add_parser("submit", help="Validate a result and open a PR")
    ps.add_argument("result", help="Path to result JSON")
    ps.add_argument("--repo", default=UPSTREAM,
                    help="Upstream repo (default: agentstatelabs/SMEEP)")
    ps.add_argument("--yes", "-y", action="store_true",
                    help="Skip confirmation prompt")
    ps.add_argument("--dry-run", action="store_true",
                    help="Validate the result and show the steps, without touching GitHub")
    ps.set_defaults(func=cmd_submit)

    pa = sub.add_parser("aggregate", help="Collect published results into one JSON file for the site")
    pa.add_argument("--out",
                    help="Where to write it (default: site/data/results.json)")
    pa.add_argument("--strict", action="store_true",
                    help="Exit non-zero if any result file had to be skipped")
    pa.set_defaults(func=cmd_aggregate)

    pl = sub.add_parser("plans", help="List the plans you can run")
    pl.set_defaults(func=cmd_plans)

    pv = sub.add_parser("version", help="Print smeep version")
    pv.set_defaults(func=cmd_version)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
