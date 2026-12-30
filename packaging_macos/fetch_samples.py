"""Fetch one public test RAW per camera for a disposable CI workspace.

Source: https://raw.pixls.us/ (each photographer's CC0 designation is required)
Terms: https://creativecommons.org/publicdomain/zero/1.0/
Catalog: https://raw.pixls.us/json/getrepository.php?set=all
Sample coverage: https://harusame64.github.io/pictkura/en/cameras.html
Run: python packaging_macos/fetch_samples.py /path/to/empty-directory
This script never uploads photos. Keep the files out of the build artifacts.
"""

import argparse
from itertools import chain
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


class ApprovedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        if parts.scheme != "https" or not approved(parts.netloc):
            raise ValueError("Unexpected sample redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, max_mib, attempts=3, timeout=45):
    opener = build_opener(ApprovedRedirect)
    for attempt in range(attempts):
        try:
            req = Request(url, headers={"User-Agent": "PhotoCurator/1.0 (RAW compatibility tests)"})
            with opener.open(req, timeout=timeout) as response:
                raw = response.read(max_mib * MIB + 1)
                if len(raw) > max_mib * MIB:
                    raise ValueError("Response exceeds size limit")
                if response.getheader("Content-Length") and len(raw) != int(response.getheader("Content-Length")):
                    raise OSError("Incomplete download")
                return raw
        except OSError:
            if attempt == attempts - 1:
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


# When the CC0 archive cannot be reached, use public camera samples offered
# for download by the source. Keep all photographs on the disposable runner.
# Never bundle, redistribute, save to a cache, or include in a public release.
EXAMPLES = {
    "ILCE-7": "https://img.photographyblog.com/reviews/sony_a7/sample_images/sony_a7_01.arw",
    "D70": "https://www.rawsamples.ch/raws/nikon/d70/RAW_NIKON_D70.NEF",
    "ILCE-6000": "https://www.rawsamples.ch/raws/sony/RAW_SONY_DSC_ILCE-6000.ARW",
    # Mirrorless Comparison, Heather Broster and Mathieu Gasquet
    # https://mirrorlesscomparison.com/galleries/sony-a6300-sample-photos/
    "ILCE-6300": "https://drive.usercontent.google.com/download?id=1E4nLTsFGV9ymBxmwqglQHICpONz76GZ6&export=download",
    # https://mirrorlesscomparison.com/galleries/sony-nex-5-sample-images/
    "NEX-5": "https://drive.usercontent.google.com/download?id=1OhwRTYCowHEmdFmamF06qCv0tZ_kNmqC&export=download",
}
REVIEWS = {"ILCE-7":"sony_a7", "ILCE-6300":"sony_a6300",
           "ILCE-6000":"sony_a6000", "NEX-5":"sony_nex_5", "D70":"nikon_d70"}


def approved(host):
    return any(host==domain or host.endswith("."+domain) for domain in (
        "raw.pixls.us", "rawsamples.ch", "photographyblog.com", "imaging-resource.com",
        "drive.usercontent.google.com", "googleusercontent.com"))


def examples(model):
    if model in EXAMPLES:
        yield EXAMPLES[model]
    sources = ["https://www.photographyblog.com/reviews/"+REVIEWS[model]+"_review"]
    if model=="ILCE-7":
        sources.append("https://www.imaging-resource.com/cameras/sony-a7-review/gallery/")
    for index in sources:
        try:
            text = fetch(index,8,attempts=1).decode("utf-8","replace")
        except (OSError, ValueError) as exc:
            print(f"Gallery unavailable at {index}: {exc}",flush=True)
            continue
        for href in re.findall(r"""href\s*=\s*["']([^"']+)["']""", text, re.I):
            link = urlsplit(urljoin(index,html.unescape(href)))
            ext = ".nef" if model=="D70" else ".arw"
            if (link.scheme in ("http","https") and approved(link.netloc) and
                    link.path.lower().endswith(ext)):
                yield link._replace(scheme="https").geturl()
                break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise ValueError("Use a fresh sample directory")
    try:
        options = discover(json.loads(fetch(CATALOG, 16, attempts=1, timeout=15))["data"])
    except (OSError, ValueError, KeyError) as exc:
        print(f"Archive unavailable: {exc}. Trying other public developer samples.", flush=True)
        options = {model:{} for model in MODELS}
    missing = []
    with tempfile.TemporaryDirectory(dir=target) as tmp:
        for model, ids in options.items():
            filename = model + (".NEF" if model == "D70" else ".ARW")
            archive = (ids[i] for i in sorted(ids)[:2])
            for url in chain(archive,examples(model)):
                try:
                    data = fetch(url,40,attempts=2,timeout=30)
                    verify_camera(data,model)
                except (OSError, ValueError, struct.error) as exc:
                    print(f"{model} sample at {urlsplit(url).hostname} unavailable: {exc}",flush=True)
                    continue
                (Path(tmp)/filename).write_bytes(data)
                print(f"{filename}  {len(data)} bytes  sha256={hashlib.sha256(data).hexdigest()}  {url}",flush=True)
                break
            else:
                missing.append(model)
        if missing:
            raise ValueError(f"No verified sample for {missing}")
        for item in Path(tmp).iterdir():
            item.rename(target/item.name)


if __name__=="__main__":
    main()
