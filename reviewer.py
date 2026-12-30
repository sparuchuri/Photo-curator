"""Opt-in Codex requests. Recheck included capacity immediately before each submission."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from curator import ROOT, PAGE, read, save, validate

PERSONAL_PLANS = {"free", "go", "plus", "pro", "prolite", "promax"}
CLI_MISSING = ("Codex CLI not found. Install the optional Codex CLI, sign in with "
               "ChatGPT, then reopen Photo Curator. Local editing still works.")


def _external_env():
    """Use the host's native libraries and Node for the separate Codex install."""
    env = os.environ.copy()
    if any(env.get(k) for k in (
        "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "AZURE_OPENAI_API_KEY",
        "CODEX_ACCESS_TOKEN", "OPENAI_API_BASE", "OPENAI_ORGANIZATION"
    )):
        raise ValueError("Remove API credentials and custom endpoints first")
    if sys.platform == "darwin":
        paths = [p for p in env.get("PATH", os.defpath).split(os.pathsep)
                 if os.path.isabs(p)]
        paths += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin",
                  str(Path.home()/".local/bin"), str(Path.home()/".npm-global/bin")]
        env["PATH"] = os.pathsep.join(dict.fromkeys(paths))
        for name in list(env):
            if name.startswith("DYLD_"):
                env.pop(name)
    if getattr(sys, "frozen", False):
        # PyInstaller alters the loader search path for its bundled libraries.
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
    return env


def gate(response, policy, now):
    if not isinstance(response, dict) or response.get("ordinaryUsageAllowed") is not True:
        raise ValueError("Included usage unconfirmed")
    limits = response.get("rateLimitsByLimitId")
    if limits is None:
        limits = {"codex": response.get("rateLimits")}
    elif isinstance(limits, dict) and response.get("rateLimits") != limits.get("codex"):
        raise ValueError("Quota summaries do not agree")
    if not isinstance(limits, dict) or "codex" not in limits:
        raise ValueError("Unknown quota bucket")
    weekly = False
    for name, bucket in limits.items():
        if not isinstance(bucket, dict) or bucket.get("limitId") not in (None, name):
            raise ValueError("Unknown quota bucket")
        if (bucket.get("rateLimitReachedType") or bucket.get("spendControlReached")
                or bucket.get("individualLimit") is not None
                or bucket.get("planType") not in (None, *PERSONAL_PLANS)):
            raise ValueError("Cannot verify included personal usage")
        credits = bucket.get("credits")
        # Additional rate windows can omit the account-wide credit information.
        # Always require it in the main Codex snapshot. Never ignore a positive balance.
        if name == "codex" or credits is not None:
            if not isinstance(credits, dict):
                raise ValueError("Unverified credit state")
            if (credits.get("hasCredits") is not False or credits.get("unlimited") is not False
                    or credits.get("balance") not in (None, "0", "0.0", "0.00")):
                raise ValueError("Credit fallback possible")
        windows = [bucket[k] for k in ("primary", "secondary") if bucket.get(k) is not None]
        if not windows:
            raise ValueError("Missing windows")
        for window in windows:
            fields = ("windowDurationMins", "usedPercent", "resetsAt")
            if not isinstance(window, dict) or any(type(window.get(k)) is not int for k in fields):
                raise ValueError("Invalid quota snapshot")
            mins, used, resets = (window[k] for k in fields)
            hours = (resets - now) / 3600
            if not 0 < hours <= mins / 60 + 0.1 or not 0 <= used <= 100:
                raise ValueError("Invalid quota snapshot")
            if mins == 10080:
                if name == "codex":
                    weekly = True
                floor = max(policy["weekly_floor"],
                            max(v for h, v in policy["weekly_hours_above"] if hours > h))
            elif 0 < mins < 10080:
                floor = policy["short_window"]
            else:
                raise ValueError("Unknown window")
            if (not 0 <= floor <= 100 or not 0 <= policy["buffer"] <= 100
                    or 100 - used <= floor + policy["buffer"]):
                raise ValueError("Quota reserve reached")
    if not weekly:
        raise ValueError("Weekly quota missing")


def query():
    """Read account metadata only, without sending a model prompt."""
    with subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, encoding="utf8", env=_external_env()) as proc:
        def rpc(n, method, params):
            msg = dict(method=method, params=params)
            if n:
                msg["id"] = n
            print(json.dumps(msg), file=proc.stdin, flush=True)
            if n:
                for line in proc.stdout:
                    reply = json.loads(line)
                    if reply.get("id") == n:
                        return reply["result"]
                raise ValueError("No server response")

        try:
            rpc(1, "initialize", {"clientInfo": {"name": "photo_curator", "version": "0.3"}})
            rpc(None, "initialized", {})
            account = rpc(2, "account/read", {"refreshToken": False}).get("account")
            if (not account or account.get("type") != "chatgpt"
                    or account.get("planType") not in PERSONAL_PLANS):
                raise PermissionError("Use personal ChatGPT sign-in")
            response = rpc(3, "account/rateLimits/read", {})
            return {key: response.get(key) for key in
                    ("ordinaryUsageAllowed", "rateLimits", "rateLimitsByLimitId")}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()


def quota_child():
    """Worker entry point shared by the Python script and frozen desktop app."""
    try:
        data = json.dumps(query(), allow_nan=False).encode("utf8")
        # A windowed app can have an inherited pipe but no sys.stdout.
        with os.fdopen(1, "wb", closefd=False) as pipe:
            pipe.write(data)
        return 0
    except FileNotFoundError:
        return 127
    except PermissionError:
        return 77
    except (ValueError, OSError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
        return 1


def _check_quota(tmp, weekly_floor):
    policy = read(ROOT/"policy.json")
    if weekly_floor is not None:
        if type(weekly_floor) is not int or not 0 <= weekly_floor <= 100:
            raise ValueError("Choose a weekly reserve from 0 to 100 percent")
        policy["weekly_floor"] = max(weekly_floor, policy["weekly_floor"])
    child = "--quota-child" if getattr(sys, "frozen", False) else str(ROOT/"reviewer.py")
    try:
        check = subprocess.run([sys.executable, child], capture_output=True, text=True,
                               encoding="utf8", timeout=25, check=False, cwd=tmp)
    except subprocess.TimeoutExpired:
        raise ValueError("Codex quota check timed out. No photo sent.") from None
    if check.returncode == 127:
        raise ValueError(CLI_MISSING)
    if check.returncode == 77:
        raise ValueError("Sign in to Codex with a personal ChatGPT account to review photos.")
    if check.returncode:
        raise ValueError("Cannot verify ChatGPT account or quota. Review paused.")
    try:
        response = json.loads(check.stdout)
    except json.JSONDecodeError:
        raise ValueError("No readable Codex quota information. Review paused.") from None
    gate(response, policy, time.time())


@contextmanager
def _single_request():
    lock = Path.home()/".photo-curator-review.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("Review already active or interrupted. Check the review lock.")
    try:
        yield
    finally:
        lock.rmdir()


def review(job, page, *, weekly_floor=None):
    with _single_request():
        run_review(job, page, weekly_floor=weekly_floor)


def submit(image, prompt, schema, weekly_floor):
    """Send a newly composed, metadata-free mosaic after a fresh allowance check."""
    if type(weekly_floor) is not int or not 0 <= weekly_floor < 100:
        raise ValueError("Codex disabled by weekly reserve")
    env = _external_env()
    with _single_request(), tempfile.TemporaryDirectory() as tmp:
        _check_quota(tmp, weekly_floor)
        contact = Path(tmp)/"contact.jpg"
        spec = Path(tmp)/"schema.json"
        result = Path(tmp)/"result.json"
        contact.write_bytes(image)
        save(spec, schema)
        args = ["codex", "exec", "--ignore-user-config", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only",
                "-c", 'approval_policy="never"', "-c", 'model_reasoning_effort="xhigh"',
                "-c", "project_doc_max_bytes=0", "-c", 'web_search="disabled"',
                "--output-schema", str(spec), "-o", str(result), "-i", str(contact), "--", "-"]
        try:
            subprocess.run(args, input=prompt.encode("utf8"), cwd=tmp, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=600, check=True)
        except FileNotFoundError:
            raise ValueError(CLI_MISSING) from None
        except subprocess.SubprocessError:
            raise ValueError("Codex could not complete this step. Check your CLI and "
                             "sign-in. The request may have used quota.") from None
        if not result.is_file() or result.is_symlink() or result.stat().st_size > 500000:
            raise ValueError("Missing or invalid Codex response")
        return read(result)


def run_review(job, page, *, weekly_floor=None):
    env = _external_env()
    album = read(job/"album.json")
    if type(page) is not int or not 1 <= page <= (len(album["photos"])+PAGE-1)//PAGE:
        raise ValueError("Invalid page")
    out = job/f"votes-{page:03}.json"
    if out.exists() or out.is_symlink():
        raise ValueError("Already reviewed")
    sheet = job/f"sheet-{page:03}.jpg"
    rows = album["photos"][(page-1)*PAGE:page*PAGE]
    ids = [row["id"] for row in rows]
    count = min(len(rows), max(2, round(2*album["target"]*PAGE/len(album["photos"]))))
    prompt = (ROOT/"editorial/prompt.md").read_text(encoding="utf8")
    prompt = prompt.replace("COUNT", str(count)).replace("IDS", ",".join(ids))
    with tempfile.TemporaryDirectory() as tmp:
        image = sheet.read_bytes()
        if hashlib.sha256(image).hexdigest() != album["sheets"][sheet.name]:
            raise ValueError("Contact sheet changed")
        # Verify included capacity before placing any image in the working folder.
        _check_quota(tmp, weekly_floor)
        sheet = Path(tmp)/"contact.jpg"
        sheet.write_bytes(image)
        result = Path(tmp)/"result.json"
        try:
            subprocess.run(["codex", "exec", "--ignore-user-config", "--ignore-rules",
                            "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                            "-o", str(result), "-i", str(sheet), "--", prompt],
                           cwd=tmp, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True, timeout=240)
        except FileNotFoundError:
            raise ValueError(CLI_MISSING) from None
        except subprocess.SubprocessError:
            raise ValueError("Codex could not finish this page. Check your CLI version "
                             "and sign-in. A request may have used quota.") from None
        votes = read(result)
        if not isinstance(votes, dict) or not isinstance(votes.get("picks"), list):
            raise ValueError("Missing review results")
        if any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
               for item in votes["picks"]):
            raise ValueError("Invalid review results")
        validate(votes["picks"], ids)
        for item in votes["picks"]:
            if not isinstance(item.get("reason"), str) or len(item["reason"]) > 500:
                raise ValueError("Missing or invalid explanation")
        save(out, votes)


if __name__ == "__main__":
    raise SystemExit(quota_child())
