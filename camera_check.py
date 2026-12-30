"""Run the real app pipeline locally on five camera files. No network access."""
from pathlib import Path
from io import BytesIO
import hashlib
import json
import tempfile
import shutil

from PIL import Image, ImageStat
import autocurate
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
MINIMUM_MP = {model: minimum for model, minimum in CAMERAS.values()}


def _source_hashes(src):
    return {p.relative_to(src): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in src.rglob("*") if p.is_file()}


def _check_output(album, dest, report, mode, models, sequence=None):
    """Validate the actual output tree, independently of the controller's counts."""
    if (report != curator.read(dest/"curation.json") or report["mode"] != mode
            or report["count"] != 3 or report["proofs"] != 3):
        raise ValueError(f"Missing {mode} picks, proofs or saved report")
    ids = album.order
    expected_order = sequence if sequence is not None else sorted(ids, key=album.ids.index)
    if len(ids) != 3 or ids != expected_order or len({models[i] for i in ids}) != 3:
        raise ValueError(f"Wrong {mode} order or a repeated camera shot")
    entries = curator.read(dest/"manifest.json")
    if len(entries) != 3 or len(list((dest/"story").glob("*.jpg"))) != 3:
        raise ValueError("Incorrect number of exported images")
    for n, (item, ident) in enumerate(zip(entries, ids), 1):
        key = f"{n:03}-{ident}"
        if item["id"] != key or item["source"] != album.rows[ident]["raw"]:
            raise ValueError("Exported sequence or RAW pairing mismatch")
        recipe = curator.read(dest/"recipes"/(key+".json"))
        if recipe["engine"] != "Core Image" or recipe["metadata"]["model"].strip().upper() != models[ident]:
            raise ValueError("Missing native camera metadata")
        if sequence is not None:
            # The fixture changed all three parameters after seeing the proof.
            for settings in (item["settings"], recipe["settings"]):
                if (settings["ev"], settings["contrast"], settings["saturation"]) != (.2, 2, 1):
                    raise ValueError("Proof critique was not applied to the final development")
        jpg = dest/"story"/(key+".jpg")
        if hashlib.sha256(jpg.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("Output checksum mismatch")
        with Image.open(jpg) as im:
            minimum = MINIMUM_MP[models[ident]]
            if im.format != "JPEG" or im.width * im.height < minimum * 10**6:
                raise ValueError("Curated output is below camera resolution")
            im.thumbnail((600, 600))
            if ImageStat.Stat(im.convert("L")).stddev[0] < 1:
                raise ValueError("Curated image appears empty")


def _automatic(src, original, work):
    """Two end-to-end curation passes on one six-frame, seven-file album."""
    (src/"Copies").mkdir()
    duplicate = "Copies/Second name.ARW"
    shutil.copyfile(src/"ILCE-7.ARW", src/duplicate)
    paired = "ILCE-6000.ARW"
    pair_id = next(i for i in original.ids if original.rows[i]["raw"] == paired)
    shutil.copyfile(original.preview(pair_id), src/"ILCE-6000.JPG")
    before = _source_hashes(src)
    job = work/"automatic"
    curator.prepare(src, job, target=3)
    album = story.Story(job)
    models = {i: CAMERAS["ILCE-7.ARW" if row["raw"] == duplicate else row["raw"]][0]
              for i, row in album.rows.items()}
    if len(models) != 6 or len(set(models.values())) != 5:
        raise ValueError("Incorrect duplicate count")
    if not any(row.get("jpg") == "ILCE-6000.JPG" and row["raw"] == paired
               for row in album.rows.values()):
        raise ValueError("The camera preview did not pair with its RAW")

    local = work/"Local story"
    first = autocurate.run(album, local, use_codex=False, weekly_floor=40)
    _check_output(album, local, first, "local", models)
    if _source_hashes(src) != before:
        raise ValueError("Local curation changed the source")

    calls = []
    sequence = []

    def fixture(image_bytes, prompt, schema, weekly_floor):
        # No account, credentials or HTTP client. Exercise actual image assembly,
        # request sequencing, response validation, proofing and export.
        step, payload, *_ = prompt.splitlines()
        request = json.loads(payload)
        ids = request["ids"]
        if (weekly_floor != 40 or len(set(ids)) != len(ids) or not ids
                or not set(ids).issubset(models) or not schema):
            raise ValueError("Invalid editorial request")
        with Image.open(BytesIO(image_bytes)) as im:
            im.load()
            if im.format != "JPEG" or im.getexif() or ImageStat.Stat(im.convert("L")).stddev[0] < 1:
                raise ValueError("Missing or invalid review JPEG")
        calls.append(step)
        if step == "ASSESS":
            if set(ids) != set(album.ids):
                raise ValueError("Assessment missed part of the album")
            return {"frames": [dict(id=i, score=95 if models[i]=="ILCE-7" else 85,
                                    caption="Camera sample", ev=.1, contrast=0, saturation=0)
                               for i in ids]}
        if step == "SEQUENCE":
            by_model = {models[i]: i for i in ids}
            if len(ids) != 5 or len(by_model) != 5 or request["target"] != 3:
                raise ValueError("Sequencing did not start with five distinct shots")
            sequence[:] = [by_model[model] for model in ("ILCE-6000", "ILCE-7", "NIKON D70")]
            if sequence == sorted(sequence, key=album.ids.index):
                sequence.reverse()
            return {"order": sequence.copy()}
        if step == "CRITIQUE" and set(ids) == set(sequence):
            return {"frames": [dict(id=i, ev=.2, contrast=2, saturation=1) for i in ids]}
        raise ValueError("Unexpected editorial stage or proof IDs")

    assisted = work/"Assisted story"
    second = autocurate.run(album, assisted, use_codex=True, weekly_floor=40, _submit=fixture)
    if calls != ["ASSESS", "SEQUENCE", "CRITIQUE"]:
        raise ValueError(f"Missing or repeated review stages: {calls}")
    _check_output(album, assisted, second, "codex", models, sequence)
    if _source_hashes(src) != before:
        raise ValueError("Assisted curation changed the source")
    return ["LOCAL CAMERA CURATION PASSED", "OFFLINE CODEX FIXTURE CURATION PASSED"]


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
        reports.extend(_automatic(src, album, Path(tmp)))
        return reports
