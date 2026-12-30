"""Fetch one public-domain RAW per camera for a disposable CI workspace.

Source: https://raw.pixls.us/ (each photographer's CC0 designation is required)
Terms: https://creativecommons.org/publicdomain/zero/1.0/
Catalog: https://raw.pixls.us/json/getrepository.php?set=all
Sample coverage: https://harusame64.github.io/pictkura/en/cameras.html
Run: python packaging_macos/fetch_samples.py /path/to/empty-directory
This script never uploads photos. Keep the files out of the build artifacts.
"""

import argparse
import hashlib
import html
import json
from pathlib import Path
import re
import struct
import tempfile
import time
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

HOST = "https://raw.pixls.us"
CATALOG = HOST + "/json/getrepository.php?set=all"
MODELS = ("ILCE-7", "ILCE-6300", "ILCE-6000", "NEX-5", "D70")
CC0 = re.compile(r"publicdomain/zero/1\.0|creative\s*commons\s*(?:0|zero)\b|\bcc[ -]?0\b", re.I)
SAMPLE = re.compile(r"/getfile\.php/(\d+)/nice/([^/]+\.(?:arw|nef))$", re.I)
MIB = 1024 * 1024


class SameHost(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        if parts.scheme != "https" or parts.netloc != "raw.pixls.us":
            raise ValueError("Unexpected sample redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, max_mib):
    opener = build_opener(SameHost)
    for attempt in range(3):
        try:
            req = Request(url, headers={"User-Agent": "PhotoCurator/1.0 (RAW compatibility tests)"})
            with opener.open(req, timeout=45) as response:
                raw = response.read(max_mib * MIB + 1)
                if len(raw) > max_mib * MIB:
                    raise ValueError("Response exceeds size limit")
                if response.getheader("Content-Length") and len(raw) != int(response.getheader("Content-Length")):
                    raise OSError("Incomplete download")
                return raw
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** (attempt + 1))


def discover(rows):
    """Extract only the public-domain download links. Refuse similar model names."""
    options = {model: {} for model in MODELS}
    for row in rows:
        cells = row.values() if isinstance(row, dict) else row
        text = html.unescape(" ".join(str(cell) for cell in cells))
        if not CC0.search(text):
            continue
        for href in re.findall(r"""href\s*=\s*["']([^"']+)["']""", text, re.I):
            parts = urlsplit(urljoin(HOST + "/", href))
            if parts.netloc != "raw.pixls.us" or parts.scheme not in ("https", "http"):
                continue
            match = SAMPLE.fullmatch(unquote(parts.path))
            if not match:
                continue
            ident, filename = match.groups()
            for model in MODELS:
                make, ext = ("Nikon", "nef") if model == "D70" else ("Sony", "arw")
                if not filename.lower().endswith("." + ext):
                    continue
                if not re.search(rf"\b{make}\b", filename, re.I):
                    continue
                if not re.search(rf"(?<![A-Za-z0-9]){re.escape(model)}(?![A-Za-z0-9])", filename, re.I):
                    continue
                options[model][int(ident)] = HOST + "/getfile.php/" + ident + "/nice/" + quote(filename, safe="")
    return options


def verify_camera(data, model):
    """Read only the TIFF Make and Model ASCII fields from IFD0 of these ARW/NEF files."""
    if not 2 * MIB <= len(data) <= 40 * MIB or data[:4] not in (b"II*\0", b"MM\0*"):
        raise ValueError("Bad RAW size or signature")
    order = "<" if data[:2] == b"II" else ">"
    offset = struct.unpack_from(order + "I", data, 4)[0]
    n = struct.unpack_from(order + "H", data, offset)[0]
    fields = {}
    for i in range(n):
        pos = offset + 2 + i * 12
        tag, kind, size, start = struct.unpack_from(order + "HHII", data, pos)
        if tag in (271, 272) and kind == 2 and 0 < size <= 128:
            start = pos + 8 if size <= 4 else start
            fields[tag] = data[start:start+size].split(b"\0")[0].decode("ascii").strip().upper()
    make = "NIKON" if model == "D70" else "SONY"
    if fields.get(271, "").split(" ")[0] != make or fields.get(272) not in (model, make + " " + model):
        raise ValueError("Missing or unexpected TIFF camera make/model")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise ValueError("Use a fresh sample directory")
    options = discover(json.loads(fetch(CATALOG, 16))["data"])
    print("CC0 catalog IDs:", {model: sorted(ids) for model, ids in options.items()}, flush=True)
    missing = [model for model, ids in options.items() if not ids]
    if missing:
        raise ValueError(f"No matching CC0 catalog entries for {missing}")
    with tempfile.TemporaryDirectory(dir=target) as tmp:
        for model, ids in options.items():
            filename = model + (".NEF" if model == "D70" else ".ARW")
            # Stable sample order. If the archive offers two modes, try the second on failure.
            for ident in sorted(ids)[:2]:
                url = ids[ident]
                try:
                    data = fetch(url, 40)
                    verify_camera(data, model)
                except (OSError, ValueError, struct.error) as exc:
                    print(f"Sample {ident} unavailable: {exc}", flush=True)
                    continue
                (Path(tmp) / filename).write_bytes(data)
                print(f"{filename}  {len(data)} bytes  sha256={hashlib.sha256(data).hexdigest()}  CC0 {url}", flush=True)
                break
            else:
                raise ValueError(f"No verified sample for {model}")
        for item in Path(tmp).iterdir():
            item.rename(target / item.name)


if __name__ == "__main__":
    main()
