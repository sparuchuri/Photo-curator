"""Local desktop state. No Tcl, network client, or automatic model calls."""
import hashlib
import os
import re
import sys
from pathlib import Path

import curator


def data_dir():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Photo Curator"
    return Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "photo-curator"


def _base(home, source, target):
    key = f"{source.resolve()}\n{target}".encode()
    return home / "Albums" / hashlib.sha256(key).hexdigest()[:24]


def job_for(home, source, target):
    base = _base(home, source, target)
    versions = [p for p in base.parent.glob(base.name + "-*")
                if p.name[len(base.name)+1:].isdigit() and (p/"inventory.json").is_file()]
    return max(versions, key=lambda p:int(p.name.split("-")[-1]), default=base)


def fresh_job(home, source, target):
    base = _base(home, source, target)
    last = job_for(home, source, target)
    idx = 1 if last == base else int(last.name.split("-")[-1])+1
    while True:
        candidate=base.with_name(f"{base.name}-{idx}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        idx+=1


def recent(home):
    root = home / "Albums"
    projects = []
    for path in root.glob("*/inventory.json"):
        try:
            item = curator.read(path)
            source = Path(item["source"])
            target = item["target"]
            if job_for(home, source, target) != path.parent:
                continue
            projects.append((path.stat().st_mtime_ns, source, target))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return sorted(projects, reverse=True)[:3]


def new_destination(parent, name):
    final = parent / (name + " — Curated")
    n = 1
    while final.exists() or final.is_symlink():
        n += 1
        final = parent / f"{name} — Curated {n}"
    return final


class Story:
    """An autosaved edit list. No additional copy of the original files."""

    def __init__(self, job):
        self.job = job
        self.plan = job / "desktop-selection.json"
        album = curator.read(job / "album.json")
        self.source = Path(album["source"])
        self.key = album["album"]
        self.target = album["target"]
        self.rows = {row["id"]: row for row in album["photos"]}
        if not self.rows or len(self.rows) != len(album["photos"]) or any(
                not re.fullmatch(r"P[0-9]{5,}", k) for k in self.rows):
            raise ValueError("Invalid album index. Prepare a fresh workspace.")
        if self.key != curator._album_id(self.source, album["photos"]):
            raise ValueError("The album index changed. Prepare a fresh workspace.")
        self.ids = list(self.rows)
        self.picks = []
        self.saved = self.plan.exists()
        if self.saved:
            data = curator.read(self.plan)
            if data["album"] != self.key:
                raise ValueError("The saved selection belongs to a previous version of this album. "
                                 "Keep the old workspace and start a new one.")
            if data["picks"]:
                curator.validate(data["picks"], self.rows)
            self.picks = data["picks"]
        self.suggestions = {}
        for votes in sorted(job.glob("votes-*.json")):
            sheet = int(votes.stem.split("-")[1])
            if not 1 <= sheet <= self.pages():
                raise ValueError("Unexpected suggestion sheet")
            self.load_votes(sheet)

    def pages(self):
        return (len(self.ids) + curator.PAGE - 1) // curator.PAGE

    def load_votes(self, sheet):
        batch = curator.read(self.job / f"votes-{sheet:03}.json")["picks"]
        curator.validate(batch, self.ids[(sheet - 1) * curator.PAGE:sheet * curator.PAGE])
        for item in batch:
            self.suggestions[item["id"]] = item

    def preview(self, ident):
        path = self.job / "previews" / (ident + ".jpg")
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != self.rows[ident]["preview_sha"]:
            raise ValueError("Preview changed. Reopen the source to restore it.")
        return path

    def ensure_current(self):
        if (self.saved != self.plan.exists() or
                (self.saved and curator.read(self.plan) != {"album": self.key, "picks": self.picks})):
            raise ValueError("Selection changed in another window. Reopen the album.")

    def commit(self, picks):
        if picks:
            curator.validate(picks, self.rows)
        self.ensure_current()
        curator.save(self.plan, {"album": self.key, "picks": picks})
        self.saved = True
        self.picks = picks

    @property
    def order(self):
        return [p["id"] for p in self.picks]

    def toggle(self, ident):
        if ident in self.order:
            self.commit([p for p in self.picks if p["id"] != ident])
        else:
            self.commit(self.picks + [{"id": ident}])

    def add_suggestions(self, visible):
        # Source builds can always develop JPEGs using Pillow.
        try:
            curator.require_renderer()
            can_edit = True
        except ValueError:
            can_edit = False
        result = self.picks.copy()
        for ident in visible:
            if ident in self.suggestions and ident not in self.order:
                item = self.suggestions[ident]
                result.append({k: item[k] for k in ("id", "ev", "contrast", "saturation")
                               if k in item and (can_edit or "raw" not in self.rows[ident] or k == "id")})
        self.commit(result)

    def move(self, ident, direction):
        items = self.picks.copy()
        index = self.order.index(ident)
        dest = index + direction
        if 0 <= dest < len(items):
            items.insert(dest, items.pop(index))
            self.commit(items)

    def adjust(self, ident, field, value):
        if field not in {"ev", "contrast", "saturation"} or ident not in self.order:
            raise ValueError("Select a frame before adjusting it")
        self.commit([dict(p, **{field: value}) if p["id"] == ident else p for p in self.picks])

    def needs_renderer(self):
        return any("raw" in self.rows[q["id"]] or any(q.get(k) for k in
                   ("ev", "contrast", "saturation")) for q in self.picks)

    def render(self, destination, progress=None):
        if not self.picks:
            raise ValueError("Select photos to export first")
        if any("raw" in self.rows[k] for k in self.order):
            curator.require_renderer()
        if curator.read(self.plan) != {"album": self.key, "picks": self.picks}:
            raise ValueError("Selection changed in another window. Reopen the album.")
        curator.export(self.job, self.plan, destination, progress=progress)
