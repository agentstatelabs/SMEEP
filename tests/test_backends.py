"""How Ollama's refusals are reported."""

import io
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


if __name__ == "__main__":
    unittest.main()
