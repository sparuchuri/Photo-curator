"""Run the real app pipeline locally on five camera files. No network access."""
from pathlib import Path
import hashlib
import tempfile
import shutil

from PIL import Image, ImageStat
import curator
import native_raw
import story


CAMERAS = {
    "ILCE-7.ARW": ("ILCE-7", 23),
    "ILCE-6300.ARW": ("ILCE-6300", 23),
    "ILCE-6000.ARW": ("ILCE-6000", 23),
    "NEX-5.ARW": ("NEX-5", 13),
    "D70.NEF": ("NIKON D70", 5),
}


def exercise(directory):
    if not native_raw.helper():
        raise RuntimeError("Run the camera suite with the packaged Mac application")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "Camera tests"
        src.mkdir()
        originals = {}
        for filename in CAMERAS:
            path = src/filename
            shutil.copyfile(directory/filename, path)
            originals[filename] = hashlib.sha256(path.read_bytes()).hexdigest()
        job = Path(tmp)/"job"
        curator.prepare(src, job)
        album = story.Story(job)
        if len(album.ids) != len(CAMERAS):
            raise ValueError("Missing camera previews")
        for ident in album.ids:
            with Image.open(album.preview(ident)) as im:
                im.load()
                if not 1000 <= max(im.size) <= 1202:
                    raise ValueError("Unexpected camera preview dimensions")
            album.toggle(ident)
        reports = []
        luminance = {}
        # Exercise real exposure changes, not just embedded thumbnail extraction.
        for step in [0, 1]:
            dest = Path(tmp)/str(step)
            for ident in album.ids:
                album.adjust(ident, "ev", step)
            album.render(dest)
            entries = curator.read(dest/"manifest.json")
            if len(entries) != len(CAMERAS):
                raise ValueError("Missing camera renders")
            for item in entries:
                name = item["source"]
                expected, minimum_mp = CAMERAS[name]
                details = curator.read(dest/"recipes"/(item["id"]+".json"))
                model = details["metadata"]["model"].strip().upper()
                if model != expected:
                    raise ValueError(f"Expected {expected}, got {model}")
                image = dest/"story"/(item["id"]+".jpg")
                with Image.open(image) as im:
                    if im.format != "JPEG" or im.width*im.height < minimum_mp*10**6:
                        raise ValueError(f"{model} output resolution too low")
                    size = im.size
                    im.thumbnail((600,600))
                    stats = ImageStat.Stat(im.convert("L"))
                    if stats.stddev[0] < 1:
                        raise ValueError(f"{model} output appears empty")
                    if step == 0:
                        luminance[model] = stats.mean[0]
                    elif stats.mean[0] <= luminance[model]+0.5:
                        raise ValueError(f"{model} brightness did not respond to exposure")
                    else:
                        reports.append(f"Camera {model} {size[0]}x{size[1]} OK, luminance {luminance[model]:.2f} -> {stats.mean[0]:.2f}")
        if {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in src.iterdir()} != originals:
            raise ValueError("Camera originals changed")
        return reports
