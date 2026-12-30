"""Offline tests of desktop story state and the boundary to the macOS renderer."""
import hashlib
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
import native_raw
import story


class AlbumTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.source = self.home / "Trip 旅"
        self.source.mkdir()
        self.job = story.job_for(self.home, self.source, 75)
        self.dest = self.home / "Export"

    def prepare(self, count=2):
        for i in range(count):
            Image.new("RGB", (40, 30), (i, 80, 90)).save(self.source / f"{i:03}.JPG")
        curator.prepare(self.source, self.job)
        return story.Story(self.job)


class StoryTests(AlbumTest):
    def test_recent_jobs_exclude_corrupt_or_unrelated_inventory(self):
        self.prepare()
        for number, target in enumerate([75, 50, 60, 80]):
            job = story.job_for(self.home, self.source, target)
            job.mkdir(parents=True, exist_ok=True)
            path = job / "inventory.json"
            if target != 75:
                curator.save(path, {"source": str(self.source), "target": target})
            stamp = 1700000000 + number
            os.utime(path, (stamp, stamp))
        for name, data in [("broken", "{"), ("foreign", (self.job/"inventory.json").read_text())]:
            folder = self.job.parent / name
            folder.mkdir()
            (folder/"inventory.json").write_text(data)
        self.assertEqual([(src, target) for _, src, target in story.recent(self.home)],
                         [(self.source, n) for n in (80, 60, 50)])

    def test_stale_writer_and_fresh_workspace(self):
        album = self.prepare()
        stale = story.Story(self.job)
        album.toggle(album.ids[0])
        with self.assertRaisesRegex(ValueError, "another window"):
            stale.toggle(stale.ids[1])
        new = story.fresh_job(self.home, self.source, 75)
        curator.prepare(self.source, new)
        self.assertEqual(story.job_for(self.home, self.source, 75), new)
        self.assertFalse(story.Story(new).picks)
        self.assertEqual(story.Story(self.job).order, album.order)

    def test_destination_collisions(self):
        for name in ["Trip — Curated", "Trip — Curated 2"]:
            (self.home / name).mkdir()
        dest = story.new_destination(self.home, "Trip")
        self.assertEqual(dest.name, "Trip — Curated 3")
        self.assertFalse(dest.exists())

    def test_order_and_edits_survive_reopen_even_after_deselection(self):
        album = self.prepare()
        a, b = album.ids
        album.toggle(a)
        album.toggle(b)
        album.adjust(a, "ev", -0.7)
        album.move(a, 1)
        album.move(a, 1)  # End of list
        restored = story.Story(self.job)
        self.assertEqual(restored.picks, [{"id": b}, {"id": a, "ev": -0.7}])
        self.assertTrue(restored.needs_renderer())
        restored.toggle(a)
        self.assertFalse(restored.needs_renderer())
        restored.toggle(b)
        self.assertEqual(story.Story(self.job).picks, [])

    def test_invalid_adjustments_or_disk_failure_leave_previous_picks(self):
        album = self.prepare()
        a, b = album.ids
        album.toggle(a)
        for args in [(b, "ev", 1), (a, "id", 0), (a, "contrast", 0.2), (a, "ev", 4)]:
            with self.assertRaises(ValueError):
                album.adjust(*args)
        with patch("curator.save", side_effect=OSError("Disk full")):
            with self.assertRaises(OSError):
                album.toggle(b)
        self.assertEqual(album.picks, [{"id": a}])
        self.assertEqual(story.Story(self.job).picks, album.picks)

    def test_selection_from_another_session_cannot_be_exported(self):
        album = self.prepare()
        with self.assertRaises(ValueError):
            album.render(self.dest)
        album.toggle(album.ids[0])
        other = story.Story(self.job)
        other.toggle(album.ids[1])
        with self.assertRaisesRegex(ValueError, "another window"):
            album.render(self.dest)
        self.assertFalse(self.dest.exists())
        curator.save(other.plan, {"album": "other", "picks": []})
        with self.assertRaisesRegex(ValueError, "previous version"):
            story.Story(self.job)

    def test_modified_previews_and_album_index_are_detected(self):
        album = self.prepare()
        album.preview(album.ids[0]).write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Preview changed"):
            album.preview(album.ids[0])
        index = self.job / "album.json"
        data = curator.read(index)
        data["photos"].reverse()
        curator.save(index, data)
        with self.assertRaisesRegex(ValueError, "index changed"):
            story.Story(self.job)

    def test_suggestions_must_belong_to_the_actual_page(self):
        album = self.prepare(curator.PAGE + 1)
        self.assertEqual(album.pages(), 2)
        curator.save(self.job/"votes-002.json", {"picks": [{"id": album.ids[0]}]})
        with self.assertRaises(ValueError):
            story.Story(self.job)

    def test_suggestions_remain_optional_and_preserve_manual_edits(self):
        a, b = self.prepare().ids
        curator.save(self.job/"votes-001.json", {"picks": [
            {"id": a, "ev": -1.0, "reason": "Light"},
            {"id": b, "contrast": 3, "reason": "Faces"}
        ]})
        album = story.Story(self.job)
        self.assertEqual(album.order, [])
        with patch("curator.require_renderer", side_effect=ValueError("Unavailable")):
            album.add_suggestions([a])
        self.assertEqual(album.picks, [{"id": a, "ev": -1.0}])
        album.adjust(a, "ev", 0.4)
        with patch("curator.require_renderer"):
            album.add_suggestions([a, b])
        self.assertEqual(album.picks, [{"id": a, "ev": 0.4}, {"id": b, "contrast": 3}])


class NativeRenderTests(AlbumTest):
    """Stub just the external helper process. Keep all Python-side validation."""

    def setUp(self):
        super().setUp()
        self.exe = self.home / "Photo Curator.app" / "Contents" / "MacOS" / "RawDevelop"
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        self.exe.chmod(0o755)

    def test_helper_only_detected_in_frozen_mac_app(self):
        with patch.object(sys, "executable", str(self.exe.parent/"Photo Curator")), \
                patch.object(sys, "frozen", True, create=True):
            with patch.object(sys, "platform", "linux"):
                self.assertIsNone(native_raw.helper())
            with patch.object(sys, "platform", "darwin"):
                self.assertEqual(native_raw.helper(), self.exe)
                self.exe.unlink()
                self.assertIsNone(native_raw.helper())

    def test_raw_only_preview_and_development(self):
        raw = self.source / "mountain.NEF"
        raw.write_bytes(b"fictional camera data")
        info = {"model": "fixture", "taken": "2025:01:02 08:20:33"}
        calls = []

        def fake(cmd, **options):
            self.assertEqual(cmd[:2], [str(self.exe), str(raw)])
            self.assertNotIn("DYLD_LIBRARY_PATH", options["env"])
            calls.append(cmd[3:])
            Image.new("RGB", (90, 60), "teal").save(cmd[2])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(info).encode(), b"")

        with patch.dict(os.environ, {"DYLD_LIBRARY_PATH": "/fake/bundle"}), \
                patch("native_raw.helper", return_value=self.exe), \
                patch("native_raw.subprocess.run", side_effect=fake), \
                patch("curator.rt", side_effect=AssertionError("Unexpected external fallback")):
            album = self.prepare(1)
            # The undated JPEG follows the RAW, even though filenames sort oppositely.
            first, second = album.ids
            self.assertEqual(album.rows[first]["date"], info["taken"])
            album.toggle(first)
            album.adjust(first, "ev", 0.7)
            album.adjust(first, "contrast", -5)
            album.adjust(first, "saturation", 8)
            album.toggle(second)
            album.render(self.dest)
        self.assertEqual(calls, [["0", "0", "0", "1200"], ["0.7", "-5", "8", "0"]])
        recipe = curator.read(self.dest / "recipes" / f"001-{first}.json")
        self.assertEqual(recipe, {"settings": album.picks[0], "engine": "Core Image", "metadata": info})
        self.assertEqual(len(list((self.dest / "recipes").iterdir())), 1)
        output = self.dest / "story" / f"001-{first}.jpg"
        entry = curator.read(self.dest/"manifest.json")[0]
        self.assertEqual(entry["sha256"], hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertEqual(raw.read_bytes(), b"fictional camera data")

    def test_paired_jpeg_preview_but_raw_export_and_adjusted_jpeg(self):
        raw = self.source / "000.NEF"
        raw.touch()
        calls = []

        def fake(source, output, settings, preview=False):
            self.assertFalse(preview)
            calls.append((source.name, settings.get("ev", 0)))
            Image.new("RGB", (100, 60)).save(output)
            return {}

        with patch("native_raw.helper", return_value=self.exe), patch("native_raw.render", side_effect=fake):
            album = self.prepare()
            self.assertEqual(calls, [])
            a, b = album.ids
            album.toggle(a)
            self.assertTrue(album.needs_renderer())
            album.toggle(b)
            album.adjust(b, "ev", -1)
            album.render(self.dest)
        self.assertEqual(calls, [("000.NEF", 0), ("001.JPG", -1)])

    def test_failed_native_render_does_not_publish_partial_album(self):
        album = self.prepare()
        for ident in album.ids:
            album.toggle(ident)
        album.adjust(album.ids[1], "ev", 1)
        error = subprocess.CompletedProcess([], 1, b"", b"Unsupported camera")
        with patch("native_raw.helper", return_value=self.exe), \
                patch("native_raw.subprocess.run", return_value=error):
            with self.assertRaisesRegex(ValueError, "Unsupported camera"):
                album.render(self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(self.home.glob(".curator-*")), [])

    def test_missing_native_helper_and_wrong_image_format(self):
        output = self.home/"test.jpg"
        with patch("native_raw.helper", return_value=None):
            with self.assertRaisesRegex(ValueError, "Missing Mac"):
                native_raw.render(self.source/"in.nef", output, {})

        def fake(cmd, **options):
            Image.new("RGB", (20, 20)).save(cmd[2], format="PNG")
            return subprocess.CompletedProcess(cmd, 0, b"{}", b"")

        with patch("native_raw.helper", return_value=self.exe), \
                patch("native_raw.subprocess.run", side_effect=fake) as run:
            with self.assertRaisesRegex(ValueError, "Invalid camera render"):
                native_raw.render(self.source/"in.nef", output, {})
            with self.assertRaises(FileExistsError):
                native_raw.render(self.source/"in.nef", output, {})
            run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
