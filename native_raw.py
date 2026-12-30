"""Interface to the Core Image helper signed into the macOS app."""
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image


def helper():
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    p = Path(sys.executable).parent / "RawDevelop"
    return p if p.is_file() and os.access(p, os.X_OK) else None


def render(src, dest, settings, preview=False):
    exe = helper()
    if not exe:
        raise ValueError("Missing Mac camera support. Reinstall Photo Curator.")
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    args = [str(exe), str(src), str(dest)]
    args.extend(str(settings.get(k, 0)) for k in ("ev","contrast","saturation"))
    args.append("1200" if preview else "0")
    env = {k:v for k,v in os.environ.items() if not k.startswith("DYLD_")}
    run = subprocess.run(args, capture_output=True, timeout=300, env=env)
    if run.returncode:
        raise ValueError(run.stderr.decode("utf8","replace")[-500:] or "Mac RAW development failed.")
    with Image.open(dest) as im:
        im.load()
        if im.format != "JPEG":
            raise ValueError("Invalid camera render")
    return json.loads(run.stdout)
