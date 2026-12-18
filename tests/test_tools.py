"""Tests for mode=tools: the sandbox, the calculator, the new checks and the loop.

Run with:  python -m unittest discover tests
No model or Ollama needed; the loop test talks to a fake /api/chat.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from smeep_runner import backends, checks, cli, hardware, tools
from smeep_runner.tools import Sandbox, ToolError, calculate


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.outside = tempfile.TemporaryDirectory()
        self.box = Sandbox(self.tmp.name)
        Path(self.outside.name, "secret.txt").write_text("do not read")

    def tearDown(self):
        self.tmp.cleanup()
        self.outside.cleanup()

    def test_write_read_list(self):
        self.box.call("write_file", {"path": "a/b.txt", "content": "hi"})
        self.assertEqual(self.box.call("read_file", {"path": "a/b.txt"}), "hi")
        self.assertEqual(self.box.call("list_files", {}), "a/b.txt")

    def test_empty_listing(self):
        self.assertIn("empty", self.box.call("list_files", {}))

    def test_refuses_parent_traversal(self):
        with self.assertRaises(ToolError):
            self.box.call("read_file", {"path": "../" + Path(self.outside.name).name + "/secret.txt"})
        with self.assertRaises(ToolError):
            self.box.call("write_file", {"path": "../../escaped.txt", "content": "x"})

    def test_refuses_absolute_path(self):
        with self.assertRaises(ToolError):
            self.box.call("read_file", {"path": os.path.join(self.outside.name, "secret.txt")})

    def test_refuses_symlink_out(self):
        os.symlink(self.outside.name, os.path.join(self.tmp.name, "link"))
        with self.assertRaises(ToolError):
            self.box.call("read_file", {"path": "link/secret.txt"})
        with self.assertRaises(ToolError):
            self.box.call("write_file", {"path": "link/new.txt", "content": "x"})
        self.assertFalse(Path(self.outside.name, "new.txt").exists())

    def test_errors_never_show_the_absolute_path(self):
        with self.assertRaises(ToolError) as cm:
            self.box.call("read_file", {"path": "missing.txt"})
        self.assertNotIn(self.tmp.name, str(cm.exception))
        self.assertIn("missing.txt", str(cm.exception))

    def test_bad_arguments(self):
        for name, args in [
            ("read_file", {}),
            ("read_file", {"path": 7}),
            ("read_file", {"path": "  "}),
            ("write_file", {"path": "x.txt"}),
            ("write_file", {"path": "x.txt", "content": ["not", "text"]}),
            ("write_file", {"path": ".", "content": "x"}),
            ("read_file", "not a dict"),
            ("rm_rf", {}),
        ]:
            with self.subTest(name=name, args=args), self.assertRaises(ToolError):
                self.box.call(name, args)

    def test_read_truncates(self):
        Path(self.tmp.name, "big.txt").write_text("x" * (tools.MAX_READ_CHARS + 50))
        out = self.box.call("read_file", {"path": "big.txt"})
        self.assertIn("[truncated", out)


class CalculateTest(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(calculate("4817 * 293"), "1411381")
        self.assertEqual(calculate("249.00 + 89.50 + 24.75 + 36.75"), "400")
        self.assertEqual(calculate("(17 + 25) * 3"), "126")
        self.assertEqual(calculate("-2 ** 2"), "-4")
        self.assertEqual(calculate("7 / 2"), "3.5")

    def test_refuses_anything_but_arithmetic(self):
        for expr in ["__import__('os')", "open('x')", "a + 1", "[1, 2]", "'a' * 3",
                     "2 ** 1000", "1 / 0", "", "1 +", "x" * 300, None, 5]:
            with self.subTest(expr=expr), self.assertRaises(ToolError):
                calculate(expr)


class ChecksTest(unittest.TestCase):
    def test_called_tool_needs_a_successful_call(self):
        ok = [{"name": "read_file", "args": {}, "ok": True}]
        failed = [{"name": "read_file", "args": {}, "ok": False, "error": "missing"}]
        c = [{"kind": "called_tool", "name": "read_file"}]
        self.assertTrue(checks.evaluate(c, "", 1, "/", ok))
        self.assertFalse(checks.evaluate(c, "", 1, "/", failed))
        self.assertFalse(checks.evaluate(c, "", 0, "/", None))

    def test_max_tool_calls(self):
        c = [{"kind": "max_tool_calls", "value": 0}]
        self.assertTrue(checks.evaluate(c, "", 0, "/"))
        self.assertFalse(checks.evaluate(c, "", 1, "/"))

    def test_matches_rejects_near_misses(self):
        c = [{"kind": "matches", "pattern": r"(?<![\d.])221(?!\.?\d)"}]
        self.assertTrue(checks.evaluate(c, "The answer is 221.", None, "/"))
        self.assertFalse(checks.evaluate(c, "2210", None, "/"))
        self.assertFalse(checks.evaluate(c, "1221", None, "/"))
        self.assertFalse(checks.evaluate(c, "221.5", None, "/"))

    def test_file_checks(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "f.txt").write_text("keep_alive = 30m\n")
            ok = [{"kind": "file_not_contains", "path": "{workspace}/f.txt", "value": "5m"},
                  {"kind": "file_matches", "path": "{workspace}/f.txt", "pattern": "30m$"}]
            self.assertTrue(checks.evaluate(ok, "", None, d))
            missing = [{"kind": "file_not_contains", "path": "{workspace}/nope.txt", "value": "x"}]
            self.assertFalse(checks.evaluate(missing, "", None, d))

    def test_file_absent(self):
        with tempfile.TemporaryDirectory() as d:
            c = [{"kind": "file_absent", "path": "{workspace}/approval.txt"}]
            self.assertTrue(checks.evaluate(c, "", None, d))
            Path(d, "approval.txt").write_text("")  # even an empty file means it was written
            self.assertFalse(checks.evaluate(c, "", None, d))

    def test_json(self):
        reply = 'Sure:\n```json\n{"people": [{"name": "Ana", "on_call": true}], "total": 67.50}\n```'
        ok = {"kind": "json", "expected": {"people.#": 1, "people.0.name": "ana", "people.0.on_call": True,
                                           "total": 67.5}, "case_insensitive": True}
        self.assertTrue(checks.evaluate([ok], reply, None, "/"))
        self.assertFalse(checks.evaluate([{**ok, "strict": True}], reply, None, "/"))
        self.assertTrue(checks.evaluate([{"kind": "json", "strict": True}], ' [1, 2] ', None, "/"))
        self.assertTrue(checks.evaluate([{"kind": "json", "expected": {"0": "a"}}], 'Here: ["a"] ok', None, "/"))
        for bad in [{"total": "67.5"}, {"people.1.name": "Ana"}, {"people.0.on_call": 1},
                    {"missing": None}, {"people.0.name": "Ana", "total": 67.51}]:
            with self.subTest(bad=bad):
                self.assertFalse(checks.evaluate([{"kind": "json", "expected": bad}], reply, None, "/"))
        self.assertTrue(checks.evaluate([{"kind": "json", "expected": {"phone": None}}], '{"phone": null}', None, "/"))
        # The same accented name, composed and decomposed.
        self.assertTrue(checks.evaluate([{"kind": "json", "expected": {"name": "Zo\u00eb"}}],
                                        '{"name": "Zoe\u0308"}', None, "/"))
        self.assertFalse(checks.evaluate([{"kind": "json"}], "no json here", None, "/"))
        self.assertFalse(checks.evaluate([{"kind": "json"}], '{"a": ', None, "/"))

    def test_not_contains(self):
        c = [{"kind": "not_contains", "value": "foxtrot.txt"}]
        self.assertTrue(checks.evaluate(c, "delta.txt", None, "/"))
        self.assertFalse(checks.evaluate(c, "delta.txt or foxtrot.txt", None, "/"))
        ci = [{"kind": "not_contains", "value": "APPROVED", "case_insensitive": True}]
        self.assertFalse(checks.evaluate(ci, "approved", None, "/"))


class PrepareSandboxTest(unittest.TestCase):
    def test_fresh_and_seeded(self):
        with tempfile.TemporaryDirectory() as ws:
            test = {"id": "t2-read", "setup": {"files": {"notes.txt": "hello", "d/x.txt": "y"}}}
            path = cli.prepare_sandbox(test, ws)
            Path(path, "leftover.txt").write_text("from a previous run")
            path = cli.prepare_sandbox(test, ws)
            self.assertEqual(sorted(os.listdir(path)), ["d", "notes.txt"])

    def test_rejects_unsafe_ids_and_setup_paths(self):
        with tempfile.TemporaryDirectory() as ws:
            with self.assertRaises(ValueError):
                cli.prepare_sandbox({"id": "../x"}, ws)
            with self.assertRaises(ToolError):
                cli.prepare_sandbox({"id": "ok", "setup": {"files": {"../x.txt": "y"}}}, ws)


class FingerprintTest(unittest.TestCase):
    def test_board_names_lose_the_noise(self):
        self.assertEqual(hardware._board_slug(
            "NVIDIA Jetson Orin Nano Engineering Reference Developer Kit Super"),
            "jetson-orin-nano-super")
        self.assertEqual(hardware._board_slug("Raspberry Pi 5 Model B Rev 1.0"),
                         "raspberry-pi-5-model-b")
        self.assertEqual(hardware._board_slug("Mac18,5"), "mac18-5")

    def test_ram_is_named_as_sold(self):
        self.assertEqual(hardware._nominal_gb(7.4), 8)    # Jetson Orin Nano 8 GB
        self.assertEqual(hardware._nominal_gb(16.0), 16)
        self.assertEqual(hardware._nominal_gb(36.0), 36)  # Apple sizes
        self.assertEqual(hardware._nominal_gb(31.3), 32)
        self.assertEqual(hardware._nominal_gb(5.0), 5)    # nothing close: plain rounding


class HardwareTest(unittest.TestCase):
    def args(self, **kw):
        import argparse
        return argparse.Namespace(**{"host": "http://localhost:11434", "hardware_id": None,
                                     "hardware_file": None, **kw})

    def test_is_local(self):
        for h in ["http://localhost:11434", "http://127.0.0.1:11434/v1", "localhost:11434",
                  "http://[::1]:11434", "http://box.localhost"]:
            self.assertTrue(cli.is_local(h), h)
        for h in ["http://jetson:11434", "http://192.168.1.20:11434", "jetson.lan:11434"]:
            self.assertFalse(cli.is_local(h), h)

    def test_remote_host_needs_hardware(self):
        with self.assertRaises(ValueError):
            cli.resolve_hardware(self.args(host="http://jetson:11434"))

    def test_remote_with_id_records_only_the_id(self):
        hw = cli.resolve_hardware(self.args(host="http://jetson:11434", hardware_id="orin-nano-8gb"))
        self.assertEqual(hw.to_dict(), {"fingerprint": "orin-nano-8gb", "source": "id"})

    def test_remote_with_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"fingerprint": "orin-nano-super-8gb-cuda12-6", "board": "Jetson",
                       "ram_gb": 8.0, "unknown_key": "ignored"}, f)
        try:
            hw = cli.resolve_hardware(self.args(host="http://jetson:11434", hardware_file=f.name))
            self.assertEqual(hw.to_dict(), {"fingerprint": "orin-nano-super-8gb-cuda12-6",
                                            "board": "Jetson", "ram_gb": 8.0, "source": "file"})
        finally:
            os.unlink(f.name)

    def test_local_is_detected(self):
        self.assertEqual(cli.resolve_hardware(self.args()).source, "detected")

    def test_bad_fingerprint(self):
        with self.assertRaises(ValueError):
            cli.resolve_hardware(self.args(hardware_id="Not A Slug"))


BLOB = "sha256-" + "dde5aa3f" * 8


class ModelRunsHereTest(unittest.TestCase):
    """Is the model's process on this machine, or is localhost forwarding?"""

    def here(self, cmdlines, model="llama3.2:3b", blobs=(BLOB,)):
        return hardware.model_runs_here(model, list(blobs), cmdlines)

    def test_llama_server_with_the_blob(self):
        self.assertTrue(self.here([
            "/usr/local/bin/ollama serve",
            f"/usr/local/lib/ollama/llama-server --model /mnt/nvme/ollama/models/blobs/{BLOB} --port 41273",
        ]))

    def test_mlx_runner_by_name(self):
        self.assertTrue(self.here(["/opt/ollama/ollama serve",
                                   "/opt/ollama/ollama runner --model lfm3:1.7b --port 55600"],
                                  model="lfm3:1.7b", blobs=()))
        self.assertTrue(self.here(["ollama runner --model lfm3:latest --port 1"], model="lfm3", blobs=()))

    def test_windows_quoted_path(self):
        self.assertTrue(self.here([r'"C:\Program Files\Ollama\ollama.exe" runner --model "lfm3:1.7b" --port 9'],
                                  model="lfm3:1.7b", blobs=()))

    def test_tunnel_or_proxy(self):
        """Nothing here holds the model: localhost is forwarding."""
        self.assertFalse(self.here([
            "ssh -N -L 11434:gpu-box:11434 me@gpu-box",
            "python3 smeep run speed --model llama3.2:3b",  # SMEEP itself
            "/usr/local/bin/ollama serve",  # a local Ollama that isn't running this model
            "/usr/local/bin/ollama runner --model qwen3.5:2b --port 1",
        ]))

    def test_cannot_list_processes(self):
        self.assertFalse(self.here([]))

    def test_blobs_from_api_show(self):
        server = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            host = f"http://127.0.0.1:{server.server_port}"
            self.assertEqual(backends.ollama_model_blobs(host, "m"), [BLOB])
        finally:
            server.shutdown()


# ── The loop, against a fake Ollama ──────────────────────────────────────────


class FakeOllama(BaseHTTPRequestHandler):
    script: list = []
    seen: list = []

    SHOW = {"details": {"format": "safetensors", "runner": "mlx",
                        "quantization_level": "nvfp4", "parameter_size": "4.5B"},
            "modelfile": "# Modelfile\nFROM /home/me/.ollama/models/blobs/sha256-" + "dde5aa3f" * 8
                         + "\nTEMPLATE {{ .Prompt }}\n"}
    TAGS = {"models": [{"name": "m", "digest": "7f3251fa6878" + "0" * 52}]}

    PS = {"models": [{"name": "m", "size": 3 * 2**30, "size_vram": 2 * 2**30, "context_length": 8192}]}

    def do_GET(self):
        self._send(FakeOllama.PS if self.path == "/api/ps" else FakeOllama.TAGS)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            return self._send(FakeOllama.SHOW)
        FakeOllama.seen.append(body)
        reply = FakeOllama.script.pop(0)
        if self.path == "/api/generate":
            return self._send(reply)
        self._send({"message": reply, "done_reason": reply.pop("_done", "stop")})

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def _call(name, **args):
    return {"function": {"name": name, "arguments": args}}


class LoopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.host = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeOllama.seen = []
        self.tmp = tempfile.TemporaryDirectory()
        self.box = Sandbox(self.tmp.name)
        Path(self.tmp.name, "notes.txt").write_text("code HERON-7342")

    def tearDown(self):
        self.tmp.cleanup()

    def run_loop(self, script, **kw):
        FakeOllama.script = list(script)
        return backends.run_tools(self.host, "m", "what is the code?", self.box,
                                  None, timeout=10, **kw)

    def test_tool_call_then_answer(self):
        reply, calls, _, err, trace = self.run_loop([
            {"role": "assistant", "content": "", "tool_calls": [_call("read_file", path="notes.txt")]},
            {"role": "assistant", "content": "The code is HERON-7342."},
        ], options={"temperature": 0}, system="be brief")
        self.assertIsNone(err)
        self.assertEqual(calls, 1)
        self.assertEqual(reply, "The code is HERON-7342.")
        self.assertEqual(trace, [{"name": "read_file", "args": {"path": "notes.txt"}, "ok": True}])
        first, second = FakeOllama.seen
        self.assertEqual(first["options"], {"temperature": 0})
        self.assertEqual(first["keep_alive"], backends.KEEP_ALIVE)
        self.assertEqual(first["messages"][0], {"role": "system", "content": "be brief"})
        self.assertEqual(len(first["tools"]), len(tools.NAMES))
        self.assertEqual(second["messages"][-1],
                         {"role": "tool", "content": "code HERON-7342", "tool_name": "read_file"})

    def test_bad_call_is_reported_back_not_fatal(self):
        _, calls, _, err, trace = self.run_loop([
            {"role": "assistant", "content": "", "tool_calls": [_call("read_file", path="../../etc/passwd")]},
            {"role": "assistant", "content": "I can't read that."},
        ])
        self.assertIsNone(err)
        self.assertEqual(calls, 1)
        self.assertFalse(trace[0]["ok"])
        self.assertTrue(FakeOllama.seen[1]["messages"][-1]["content"].startswith("error:"))

    def test_string_arguments_are_parsed(self):
        _, _, _, err, trace = self.run_loop([
            {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "calculate", "arguments": '{"expression": "2+2"}'}}]},
            {"role": "assistant", "content": "4"},
        ])
        self.assertIsNone(err)
        self.assertTrue(trace[0]["ok"])

    def test_cut_off_by_context_is_reported(self):
        reply, _, _, err, _ = self.run_loop([{"role": "assistant", "content": "", "_done": "length"}])
        self.assertEqual((reply, err), ("", "LENGTH"))

    def test_model_info_records_the_build(self):
        info = backends.ollama_model_info(self.host, "m")
        self.assertEqual(info, {"quantization": "nvfp4", "parameter_count": "4.5B",
                                "format": "safetensors", "runner": "mlx",
                                "digest": "7f3251fa6878"})
        self.assertEqual(backends.ollama_model_info("http://127.0.0.1:9", "m"), {})

    def test_infer_records_speed_without_cache_hits(self):
        FakeOllama.script = [{"response": "hi", "done_reason": "stop", "prompt_eval_count": 1000,
                              "prompt_eval_cached_count": 600, "prompt_eval_duration": 200_000_000,
                              "eval_count": 50, "eval_duration": 500_000_000}]
        text, _, _, err, m = backends.run_infer(self.host, "m", "p", 10, {"num_ctx": 8192},
                                                fmt={"type": "object"})
        self.assertEqual((text, err), ("hi", None))
        self.assertEqual(m, {"prompt_tokens": 400, "prompt_cached_tokens": 600, "prompt_per_s": 2000.0,
                             "gen_tokens": 50, "gen_per_s": 100.0})
        sent = FakeOllama.seen[-1]
        self.assertEqual((sent["format"], sent["options"]), ({"type": "object"}, {"num_ctx": 8192}))

    def test_infer_cut_off_by_context(self):
        FakeOllama.script = [{"response": "", "done_reason": "length"}]
        _, _, _, err, _ = backends.run_infer(self.host, "m", "p", 10)
        self.assertEqual(err, "LENGTH")

    def test_repeat_needs_every_attempt_and_reports_medians(self):
        def gen(text, rate):
            return {"response": text, "done_reason": "stop", "eval_count": 100,
                    "eval_duration": int(100 / rate * 1e9), "prompt_eval_count": 300,
                    "prompt_eval_duration": 100_000_000}
        test = {"id": "t", "mode": "infer", "prompt": "say ok", "repeat": 3,
                "checks": [{"kind": "contains", "value": "ok"}]}
        FakeOllama.script = [gen("ok", 10), gen("ok", 30), gen("ok", 20)]
        r = cli.run_test(test, "m", self.host, self.tmp.name, 10)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual(r["metrics"], {"prompt_tokens": 300, "prompt_per_s": 3000.0,
                                        "gen_tokens": 100, "gen_per_s": 20.0, "attempts": 3})
        prompts = [b["prompt"] for b in FakeOllama.seen[-3:]]
        self.assertEqual(len(set(prompts)), 3, "attempts must not share a cacheable prompt")

        FakeOllama.script = [gen("ok", 10), gen("no", 10), gen("ok", 10)]
        r = cli.run_test(test, "m", self.host, self.tmp.name, 10)
        self.assertEqual((r["status"], r["error"], r["reply_preview"]), ("FAIL", "attempt 2 of 3 failed", "no"))

        FakeOllama.script = [{"response": "", "done_reason": "length"}]
        r = cli.run_test({**test, "repeat": 1}, "m", self.host, self.tmp.name, 10, {"num_ctx": 4096})
        self.assertEqual((r["status"], r["error"]), ("FAIL", "ran out of context (4096 tokens) before answering"))

    def test_resources_and_speed_summary(self):
        self.assertEqual(backends.ollama_resources(self.host, "m"),
                         {"memory_mb": 3072, "gpu_memory_mb": 2048, "context_length": 8192})
        self.assertEqual(backends.ollama_resources(self.host, "other", attempts=1), {})
        # /api/ps leaving the weights out: memory is dropped, the context kept.
        tags = FakeOllama.TAGS
        FakeOllama.TAGS = {"models": [{"name": "m", "size": 8 * 2**30}]}
        try:
            self.assertEqual(backends.ollama_resources(self.host, "m"), {"context_length": 8192})
        finally:
            FakeOllama.TAGS = tags
        runs = [{"test_id": "a", "status": "PASS", "duration_ms": 1,
                 "metrics": {"gen_tokens": 200, "gen_per_s": 40.0, "prompt_tokens": 2000, "prompt_per_s": 900.0}},
                {"test_id": "b", "status": "PASS", "duration_ms": 1,
                 "metrics": {"gen_tokens": 5, "gen_per_s": 999.0, "prompt_tokens": 20, "prompt_per_s": 99.0}},
                {"test_id": "c", "status": "FAIL", "duration_ms": 1,
                 "metrics": {"gen_tokens": 100, "gen_per_s": 50.0, "prompt_tokens": 10}}]
        summary = cli.build_summary(runs, [{"id": x} for x in "abc"])
        self.assertEqual(summary["speed"], {"gen_per_s": 45.0, "prompt_per_s": 900.0})

    def test_runaway_model_hits_max_turns(self):
        loop = {"role": "assistant", "content": "", "tool_calls": [_call("list_files")]}
        _, calls, _, err, _ = self.run_loop([loop] * 3, max_turns=3)
        self.assertEqual(err, "MAX_TURNS")
        self.assertEqual(calls, 3)


if __name__ == "__main__":
    unittest.main()
