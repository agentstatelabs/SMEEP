"""The OpenAI-compatible backend (--api openai), against a fake server."""

import argparse
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from smeep_runner import cli, openai_api
from smeep_runner.tools import Sandbox


class FakeOpenAI(BaseHTTPRequestHandler):
    """Replies are scripted: each POST pops the next one. A reply with
    "_stream" is sent as server-sent events, one chunk per entry."""
    script: list = []
    seen: list = []
    headers_seen: list = []

    def do_GET(self):
        self._json(200, {"object": "list", "data": [{"id": "m"}, {"id": "other"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOpenAI.seen.append(body)
        FakeOpenAI.headers_seen.append(dict(self.headers))
        reply = FakeOpenAI.script.pop(0)
        if "_status" in reply:
            return self._json(reply["_status"], reply["body"])
        if "_stream" in reply:
            data = b"".join(f"data: {json.dumps(c)}\n\n".encode() for c in reply["_stream"])
            data += b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._json(200, reply)

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def delta(text=None, finish=None, **extra):
    d = {"content": text} if text is not None else {}
    d.update(extra)
    return {"choices": [{"index": 0, "delta": d, "finish_reason": finish}]}


def message(content=None, tool_calls=None, finish="stop"):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": msg, "finish_reason": finish}]}


def call(id_, name, **args):
    return {"id": id_, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class OpenAITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeOpenAI)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.host = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeOpenAI.seen = []
        FakeOpenAI.headers_seen = []

    def test_base_url(self):
        self.assertEqual(openai_api.base_url("http://box:8000"), "http://box:8000/v1")
        self.assertEqual(openai_api.base_url("http://box:8000/v1/"), "http://box:8000/v1")
        self.assertEqual(openai_api.base_url("box:1234"), "http://box:1234/v1")

    def test_models(self):
        self.assertEqual(openai_api.models(self.host), (["m", "other"], ""))

    def test_streamed_infer_with_metrics(self):
        FakeOpenAI.script = [{"_stream": [
            delta(reasoning_content="thinking"),
            delta("The "), delta("answer"), delta("", finish="stop"),
            {"choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 9,
                                      "prompt_tokens_details": {"cached_tokens": 4}}},
        ]}]
        text, _, ms, err, metrics = openai_api.run_infer(
            self.host, "m", "q?", 10, {"temperature": 0, "seed": 42, "num_ctx": 8192,
                                       "num_predict": 50}, {"type": "object"})
        self.assertIsNone(err)
        self.assertEqual(text, "The answer")
        self.assertEqual(metrics["prompt_tokens"], 16)
        self.assertEqual(metrics["prompt_cached_tokens"], 4)
        self.assertEqual(metrics["gen_tokens"], 9)
        self.assertIn("prompt_per_s", metrics)
        self.assertIn("gen_per_s", metrics)
        sent = FakeOpenAI.seen[0]
        self.assertEqual(sent["messages"], [{"role": "user", "content": "q?"}])
        self.assertEqual((sent["temperature"], sent["seed"], sent["max_tokens"]), (0, 42, 50))
        self.assertNotIn("num_ctx", sent)
        self.assertEqual(sent["response_format"],
                         {"type": "json_schema", "json_schema": {"name": "answer", "schema": {"type": "object"}}})
        self.assertTrue(sent["stream"])

    def test_json_format(self):
        FakeOpenAI.script = [{"_stream": [delta("{}", finish="stop")]}]
        openai_api.run_infer(self.host, "m", "q", 10, None, "json")
        self.assertEqual(FakeOpenAI.seen[0]["response_format"], {"type": "json_object"})

    def test_server_that_wont_stream(self):
        FakeOpenAI.script = [{**message("plain"), "usage": {"prompt_tokens": 5, "completion_tokens": 2}}]
        text, _, _, err, metrics = openai_api.run_infer(self.host, "m", "q", 10)
        self.assertEqual((text, err), ("plain", None))
        self.assertEqual(metrics, {"prompt_tokens": 5, "gen_tokens": 2})

    def test_cut_off(self):
        FakeOpenAI.script = [{"_stream": [delta("", finish="length")]}]
        self.assertEqual(openai_api.run_infer(self.host, "m", "q", 10)[3], "LENGTH")

    def test_error_body(self):
        FakeOpenAI.script = [{"_status": 404, "body": {"error": {"message": "model 'x' not found",
                                                                  "type": "invalid_request_error"}}}]
        self.assertEqual(openai_api.run_infer(self.host, "x", "q", 10)[3], "HTTP 404: model 'x' not found")

    def test_api_key_only_from_smeep_variable(self):
        FakeOpenAI.script = [{"_stream": [delta("a", finish="stop")]}] * 2
        old = {k: os.environ.pop(k, None) for k in ("SMEEP_API_KEY", "OPENAI_API_KEY")}
        try:
            os.environ["OPENAI_API_KEY"] = "sk-meant-for-openai"
            openai_api.run_infer(self.host, "m", "q", 10)
            os.environ["SMEEP_API_KEY"] = "local-key"
            openai_api.run_infer(self.host, "m", "q", 10)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
        self.assertNotIn("Authorization", FakeOpenAI.headers_seen[0])
        self.assertEqual(FakeOpenAI.headers_seen[1]["Authorization"], "Bearer local-key")

    def test_tool_loop(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "notes.txt").write_text("code HERON-7342")
            FakeOpenAI.script = [
                message(None, [call("call_1", "read_file", path="notes.txt")], finish="tool_calls"),
                message("The code is HERON-7342."),
            ]
            reply, calls, _, err, trace = openai_api.run_tools(
                self.host, "m", "what is the code?", Sandbox(d), None, timeout=10,
                options={"temperature": 0}, system="Use tools.")
        self.assertIsNone(err)
        self.assertEqual((reply, calls), ("The code is HERON-7342.", 1))
        self.assertTrue(trace[0]["ok"])
        second = FakeOpenAI.seen[1]["messages"]
        self.assertEqual([m["role"] for m in second], ["system", "user", "assistant", "tool"])
        self.assertEqual(second[3]["tool_call_id"], "call_1")
        self.assertIn("HERON-7342", second[3]["content"])
        self.assertEqual(FakeOpenAI.seen[0]["tools"][0]["type"], "function")
        self.assertFalse(FakeOpenAI.seen[0]["stream"])


class HardwareTest(unittest.TestCase):
    def args(self, **kw):
        return argparse.Namespace(**{"host": "http://localhost:8000", "api": "openai",
                                     "hardware_id": None, "hardware_file": None, **kw})

    def test_needs_hardware(self):
        """Over the OpenAI API SMEEP can't see where the model runs, even on localhost."""
        with self.assertRaisesRegex(ValueError, "--hardware-file"):
            cli.resolve_hardware(self.args())

    def test_with_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"fingerprint": "x86-64-rtx-5090-32gb-cuda12-8", "gpu": "NVIDIA GeForce RTX 5090"}, f)
        try:
            hw = cli.resolve_hardware(self.args(hardware_file=f.name))
        finally:
            os.unlink(f.name)
        self.assertEqual(hw.source, "file")
        self.assertEqual(hw.gpu, "NVIDIA GeForce RTX 5090")


if __name__ == "__main__":
    unittest.main()
