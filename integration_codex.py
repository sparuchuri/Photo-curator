"""Opt-in CLI transport test. Run python integration_codex.py with Codex on PATH.

Uses the genuine executable and a loopback Responses fixture, never a model or a
real account. In CI run in a disposable network namespace with only loopback up.
"""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image
import reviewer

PROMPT = "Fixture: report the selected ID."
ANSWER = {"selected": "P00001"}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["selected"],
          "properties": {"selected": {"type": "string"}}}


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/responses" or self.headers.get("Authorization"):
            self.send_error(403)
            return
        self.server.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        events = [
            {"type": "response.created", "response": {"id": "resp_1"}},
            {"type": "response.output_item.done", "item": {
                "id": "msg_1", "type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": json.dumps(ANSWER)}]}},
            {"type": "response.completed", "response": {
                "id": "resp_1", "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())


class CodexTransport(unittest.TestCase):
    def test_image_schema_and_result(self):
        cli = shutil.which("codex")
        self.assertTrue(cli, "Install Codex CLI first")
        jpg = BytesIO()
        Image.new("RGB", (96, 64), "navy").save(jpg, "JPEG")
        with (ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server,
              tempfile.TemporaryDirectory() as home):
            server.requests = []
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            root = f"http://127.0.0.1:{server.server_port}"
            env = {"PATH": os.environ["PATH"], "HOME": home, "CODEX_HOME": home,
                   "TMPDIR": home, "NO_PROXY": "127.0.0.1", "HTTPS_PROXY": root,
                   "HTTP_PROXY": root, "ALL_PROXY": root}
            real_run = subprocess.run

            def local_cli(args, **kwargs):
                self.assertEqual(args[:2], ["codex", "exec"])
                self.assertEqual(Path(kwargs["cwd"]).parent.resolve(), Path(home).resolve())
                provider = ('model_providers.fixture={name="Local fixture", '
                            f'base_url="{root}/v1", wire_api="responses", '
                            'request_max_retries=0, stream_max_retries=0}')
                cmd = [cli, "exec", "-m", "gpt-5.4", "-c", 'model_provider="fixture"',
                       "-c", provider, "-c", f'chatgpt_base_url="{root}"',
                       "-c", "analytics.enabled=false", "-c", "project_doc_max_bytes=0", *args[2:]]
                kwargs.update(env=env, timeout=30, stderr=subprocess.PIPE)
                try:
                    return real_run(cmd, **kwargs)
                except subprocess.CalledProcessError as exc:
                    self.fail(exc.stderr.decode(errors="replace")[-1500:])

            try:
                with (patch.dict(os.environ, env, clear=True), patch.object(tempfile, "tempdir", home),
                      patch("reviewer._check_quota") as quota,
                      patch("reviewer.subprocess.run", local_cli)):
                    result = reviewer.submit(jpg.getvalue(), PROMPT, SCHEMA, 40)
                quota.assert_called_once()
                self.assertEqual(result, ANSWER)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(len(server.requests), 1)
        request = server.requests[0]
        self.assertEqual(request["text"]["format"]["schema"], SCHEMA)
        self.assertEqual(request["reasoning"]["effort"], "xhigh")
        parts = [p for msg in request["input"] if msg.get("role") == "user" for p in msg["content"]]
        self.assertIn(PROMPT, [p.get("text") for p in parts])
        urls = [p["image_url"] for p in parts if p["type"] == "input_image"]
        self.assertEqual(len(urls), 1)
        with Image.open(BytesIO(base64.b64decode(urls[0].split(",", 1)[1]))) as image:
            self.assertEqual(image.size, (96, 64))


if __name__ == "__main__":
    unittest.main(verbosity=2)
