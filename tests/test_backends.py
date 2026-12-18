"""How Ollama's replies and refusals are read."""

import io
import json
import unittest
import urllib.error

from smeep_runner import backends


def http_error(code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x/api/chat", code, "Bad Request", {}, io.BytesIO(body))


class HttpErrorTest(unittest.TestCase):
    def test_ollama_json_error_is_reported(self):
        e = http_error(400, b'{"error":"registry.ollama.ai/library/gemma3:1b does not support tools"}')
        self.assertEqual(backends._http_error(e),
                         "HTTP 400: registry.ollama.ai/library/gemma3:1b does not support tools")

    def test_plain_body(self):
        self.assertEqual(backends._http_error(http_error(500, b"boom")), "HTTP 500: boom")

    def test_empty_body_falls_back_to_reason(self):
        self.assertEqual(backends._http_error(http_error(404, b"")), "HTTP 404: Bad Request")


def ndjson(*chunks) -> bytes:
    return "\n".join(json.dumps(c) for c in chunks).encode() + b"\n"


class ReplyTest(unittest.TestCase):
    def test_single_reply(self):
        self.assertEqual(backends._reply(b'{"response": "hi", "done": true}'),
                         {"response": "hi", "done": True})

    def test_streamed_generate(self):
        body = ndjson(
            {"model": "m", "response": "The ", "done": False},
            {"model": "m", "response": "answer", "done": False},
            {"model": "m", "response": "", "done": True, "done_reason": "stop",
             "eval_count": 2, "eval_duration": 1000000000},
        )
        data = backends._reply(body)
        self.assertEqual(data["response"], "The answer")
        self.assertEqual(data["done_reason"], "stop")
        self.assertEqual(backends._metrics(data), {"gen_tokens": 2, "gen_per_s": 2.0})

    def test_streamed_chat_with_tool_call(self):
        call = {"function": {"name": "read_file", "arguments": {"path": "a.txt"}}}
        body = ndjson(
            {"message": {"role": "assistant", "content": "", "thinking": "Need "}, "done": False},
            {"message": {"role": "assistant", "content": "", "thinking": "the file",
                         "tool_calls": [call]}, "done": False},
            {"message": {"role": "assistant", "content": ""}, "done": True,
             "done_reason": "stop"},
        )
        msg = backends._reply(body)["message"]
        self.assertEqual(msg, {"role": "assistant", "content": "",
                               "thinking": "Need the file", "tool_calls": [call]})

    def test_streamed_error(self):
        body = ndjson({"response": "a", "done": False}, {"error": "model crashed"})
        with self.assertRaisesRegex(RuntimeError, "model crashed"):
            backends._reply(body)

    def test_not_json(self):
        with self.assertRaises(json.JSONDecodeError):
            backends._reply(b"<html>Bad Gateway</html>")


if __name__ == "__main__":
    unittest.main()
