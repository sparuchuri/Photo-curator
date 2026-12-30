"""Quota controller and worker tests. All Codex responses come from local fixtures."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import curator
import reviewer


def snapshot():
    return {
        "ordinaryUsageAllowed": True,
        "rateLimits": {
            "credits": {"hasCredits": False, "unlimited": False},
            "primary": {"usedPercent": 60, "windowDurationMins": 10080, "resetsAt": 3700},
            "planType": "pro"
        }
    }


class ReviewChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.job = self.root/"job"
        src = self.root/"src"
        src.mkdir()
        Image.new("RGB", (20, 10)).save(src/"family.jpg")
        curator.prepare(src, self.job)
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root)}, clear=True))

    def test_credits_and_nonpersonal_accounts_blocked(self):
        for overrides in [
            {"credits": None}, {"credits": {}}, {"spendControlReached": True},
            {"credits": dict(hasCredits=False, unlimited=False, balance="3.45")},
            {"planType": "business"}, {"individualLimit": {"limit": "10"}},
            {"primary": {"resetsAt": None, "windowDurationMins": 10080, "usedPercent": 0}}
        ]:
            with self.subTest(overrides=overrides):
                state = snapshot()
                state["rateLimits"].update(overrides)
                with self.assertRaises(ValueError):
                    reviewer.gate(state, curator.read(curator.ROOT/"policy.json"), 100)

    def test_reserve_can_only_increase(self):
        original = (curator.ROOT/"policy.json").read_bytes()
        for used, floor in [(60, 35), (85, 0)]:
            response = snapshot()
            response["rateLimits"]["primary"]["usedPercent"] = used
            answer = subprocess.CompletedProcess([], 0, json.dumps(response), "")
            with patch("reviewer.subprocess.run", return_value=answer) as run, \
                    patch("reviewer.time.time", return_value=100):
                with self.assertRaisesRegex(ValueError, "reserve"):
                    reviewer.review(self.job, 1, weekly_floor=floor)
                self.assertEqual(run.call_count, 1)
        self.assertEqual((curator.ROOT/"policy.json").read_bytes(), original)

    def test_refuse_invalid_limits_and_api_keys_before_subprocess(self):
        with patch("reviewer.subprocess.run") as run:
            for floor in [101, -1, False, 0.4]:
                with self.assertRaises(ValueError):
                    reviewer.review(self.job, 1, weekly_floor=floor)
            with patch.dict(os.environ, {"CODEX_API_KEY": "test-only"}):
                with self.assertRaisesRegex(ValueError, "credentials"):
                    reviewer.review(self.job, 1)
            run.assert_not_called()

    def test_frozen_child_invocation(self):
        def fake(args, **kwargs):
            self.assertEqual(args, [sys.executable, "--quota-child"])
            self.assertTrue(kwargs["capture_output"])
            self.assertEqual(list(Path(kwargs["cwd"]).iterdir()), [])
            return subprocess.CompletedProcess(args, 127, "", "")

        with patch("reviewer.subprocess.run", side_effect=fake), \
                patch.object(sys, "frozen", True, create=True):
            with self.assertRaisesRegex(ValueError, "Codex CLI not found"):
                reviewer.review(self.job, 1)
        self.assertFalse((self.root/".photo-curator-review.lock").exists())

    def test_worker_failure_prevents_photo_submission(self):
        replies = [subprocess.CompletedProcess([], code, "no data", "") for code in (0, 77, 1)]
        replies.append(subprocess.TimeoutExpired([], 25))
        for reply in replies:
            with patch("reviewer.subprocess.run", side_effect=[reply]) as run:
                with self.assertRaises(ValueError):
                    reviewer.review(self.job, 1)
                self.assertEqual(run.call_count, 1)

    def test_worker_with_no_sys_stdout(self):
        reply = io.BytesIO()
        with patch.object(sys, "stdout", None), patch("reviewer.query", return_value=snapshot()), \
                patch("reviewer.os.fdopen") as fdopen:
            fdopen.return_value.__enter__.return_value = reply
            self.assertEqual(reviewer.quota_child(), 0)
            fdopen.assert_called_once_with(1, "wb", closefd=False)
        self.assertEqual(json.loads(reply.getvalue()), snapshot())

    def test_finder_environment(self):
        with patch.object(sys, "platform", "darwin"), patch.object(sys, "frozen", True, create=True), \
                patch.dict(os.environ, {"PATH": ".:/usr/bin", "DYLD_LIBRARY_PATH": "/bundle",
                                        "LD_LIBRARY_PATH": "/bundle", "LD_LIBRARY_PATH_ORIG": "/outside"}):
            cleaned = reviewer._external_env()
            self.assertIn("/usr/local/bin", cleaned["PATH"].split(":"))
            self.assertIn("/opt/homebrew/bin", cleaned["PATH"].split(":"))
            self.assertNotIn(".", cleaned["PATH"].split(":"))
            self.assertNotIn("DYLD_LIBRARY_PATH", cleaned)
            self.assertEqual(cleaned["LD_LIBRARY_PATH"], "/outside")
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")

    def test_disagreeing_credit_snapshots(self):
        reply = snapshot()
        alias = snapshot()["rateLimits"]
        reply["rateLimitsByLimitId"] = {"codex": alias}
        reviewer.gate(reply, curator.read(curator.ROOT/"policy.json"), 100)
        reply["rateLimits"]["credits"]["hasCredits"] = True
        with self.assertRaises(ValueError):
            reviewer.gate(reply, curator.read(curator.ROOT/"policy.json"), 100)

    def test_windowed_pipe_roundtrip(self):
        # The worker cannot call a CLI. Replace the network boundary with a
        # fixed response while exercising real descriptor/PIPE handling.
        program = """
import json, sys, reviewer
reviewer.query = lambda: json.loads(sys.argv[1])
sys.stdout = None
raise SystemExit(reviewer.quota_child())
"""
        result = subprocess.run([sys.executable, "-c", program, json.dumps(snapshot())],
                                cwd=curator.ROOT, capture_output=True, timeout=20, check=True)
        self.assertEqual(json.loads(result.stdout), snapshot())

    def test_quota_rpc_uses_metadata_only(self):
        calls = []
        for account, expected in [
            ({"type": "apiKey"}, 77),
            ({"type": "chatgpt", "planType": "business"}, 77),
            ({"type": "chatgpt", "planType": "pro"}, 0)
        ]:
            messages = [{"id": 1, "result": {}}, {"id": 2, "result": {"account": account}},
                        {"id": 3, "result": snapshot()}]
            with patch("reviewer.subprocess.Popen") as popen, patch("reviewer.os.fdopen"):
                proc = popen.return_value.__enter__.return_value
                proc.stdin = io.StringIO()
                proc.stdout = map(json.dumps, messages)
                self.assertEqual(reviewer.quota_child(), expected)
                self.assertEqual(popen.call_args.args[0], ["codex", "app-server"])
                calls = [json.loads(line)["method"] for line in proc.stdin.getvalue().splitlines()]
                self.assertEqual(calls[:3], ["initialize", "initialized", "account/read"])
                self.assertEqual(calls[3:], ["account/rateLimits/read"] if not expected else [])
                proc.terminate.assert_called_once()
                proc.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
