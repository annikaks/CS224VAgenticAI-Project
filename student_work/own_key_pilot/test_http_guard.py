"""Verify the request cap using a fake requests module; no network calls."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class HttpGuardTest(unittest.TestCase):
    def test_http_error_metadata_excludes_secret_and_content(self):
        guard = Path(__file__).resolve().parent / "http_guard"
        with tempfile.TemporaryDirectory(prefix="cs224v_http_log_test_") as temporary:
            folder = Path(temporary)
            (folder / "requests.py").write_text(
                'class Response:\n'
                '    status_code = 429\n'
                '    def json(self):\n'
                '        return [{"error": {"status": "RESOURCE_EXHAUSTED",\n'
                '            "message": "Bearer FAKE_SECRET_123 FAKE_SECRET_123 " + "x" * 1200},\n'
                '            "choices": [{"finish_reason": "length",\n'
                '                "message": {"content": "PRIVATE_SUCCESS_CONTENT"}}],\n'
                '            "usage": {"prompt_tokens": 12, "completion_tokens": 3,\n'
                '                "unexpected_text": "PRIVATE_SUCCESS_CONTENT"}}]\n'
                'def post(url, *args, **kwargs):\n'
                '    return Response()\n'
            )
            counter = folder / "counter.json"
            counter.write_text(json.dumps({"attempts": 0, "limit": 20}))
            env = {
                "PATH": os.defpath,
                "PYTHONPATH": str(folder) + os.pathsep + str(guard),
                "CS224V_HTTP_COUNTER": str(counter),
            }
            result = subprocess.run([
                sys.executable, "-c",
                'import requests; requests.post('
                '"https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", '
                'headers={"Authorization": "Bearer FAKE_SECRET_123"}, '
                'json={"private_prompt": "PRIVATE_REQUEST_BODY"})',
            ], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            text = (folder / "http_attempts.jsonl").read_text()
            record = json.loads(text)
            self.assertEqual(record["http_status"], 429)
            self.assertEqual(record["api_error"]["status"], "RESOURCE_EXHAUSTED")
            self.assertEqual(record["finish_reasons"], ["length"])
            self.assertEqual(record["usage"], {"prompt_tokens": 12, "completion_tokens": 3})
            self.assertLessEqual(len(record["api_error"]["message"]), 1000)
            for private in ["FAKE_SECRET_123", "PRIVATE_SUCCESS_CONTENT", "PRIVATE_REQUEST_BODY"]:
                self.assertNotIn(private, text)

    def test_cap_survives_separate_python_processes(self):
        guard = Path(__file__).resolve().parent / "http_guard"
        with tempfile.TemporaryDirectory(prefix="cs224v_guard_test_") as temporary:
            folder = Path(temporary)
            # This replaces requests completely, so the test cannot send HTTP.
            (folder / "requests.py").write_text(
                'def post(url, *args, **kwargs):\n'
                '    assert kwargs["allow_redirects"] is False\n'
                '    return "LOCAL_FAKE_RESPONSE"\n'
            )
            counter = folder / "counter.json"
            counter.write_text(json.dumps({"attempts": 0, "limit": 20}))
            env = {
                "PATH": os.defpath,
                "PYTHONPATH": str(folder) + os.pathsep + str(guard),
                "CS224V_HTTP_COUNTER": str(counter),
            }
            code = (
                'import requests; '
                'assert requests.post.cs224v_request_guard; '
                'assert requests.post('
                '"https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"'
                ') == "LOCAL_FAKE_RESPONSE"'
            )
            for attempt in range(20):
                result = subprocess.run(
                    [sys.executable, "-c", code], env=env,
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
            blocked = subprocess.run(
                [sys.executable, "-c", code], env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("20 Gemini model POST attempts", blocked.stderr)
            self.assertEqual(json.loads(counter.read_text())["attempts"], 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
