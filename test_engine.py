"""Desktop engine checks with temporary folders only. No model or network access."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import curator as engine


class Cancelled(Exception):
    pass


class DesktopEngineTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / "Holiday photos 旅"
        self.source.mkdir()
        self.job = self.root / "Work"
        self.destination = self.root / "My story"
        self.plan = self.job / "selection.json"
        for name, color in (("A.JPG", "orange"), ("B.jpeg", "blue")):
            Image.new("RGB", (81, 109), color).save(self.source / name)

    def prepare(self):
        engine.prepare(self.source, self.job)
        album = engine.read(self.job / "album.json")
        engine.save(self.plan, {
            "album": album["album"],
            "picks": [{"id": "P00002"}, {"id": "P00001"}]
        })

    @staticmethod
    def stop_after_first(done, total, message):
        if done == 1:
            raise Cancelled

    def test_interrupted_prepare_resumes_cached_work_with_progress(self):
        with self.assertRaises(Cancelled):
            engine.prepare(self.source, self.job, progress=self.stop_after_first)
        self.assertFalse((self.job / "album.json").exists())
        events = []
        with patch.object(engine, "preview", wraps=engine.preview) as preview:
            engine.prepare(self.source, self.job, progress=lambda *args: events.append(args))
            self.assertEqual(preview.call_count, 1)
        self.assertEqual([e[0] for e in events[:3]], [0, 1, 2])
        self.assertTrue(all(total == 2 and text for _, total, text in events))

    def test_interrupted_export_removes_staging_and_can_be_retried(self):
        self.prepare()
        with self.assertRaises(Cancelled):
            engine.export(self.job, self.plan, self.destination, progress=self.stop_after_first)
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.root.glob(".curator-*")), [])
        events = []
        engine.export(self.job, self.plan, self.destination, progress=lambda *args: events.append(args))
        self.assertEqual([e[0] for e in events[:3]], [0, 1, 2])
        self.assertEqual((self.destination / "story/001-P00002.jpg").read_bytes(),
                         (self.source / "B.jpeg").read_bytes())

    def test_final_sheet_cancellation_does_not_publish(self):
        self.prepare()

        def stop(done, total, message):
            if "sheet" in message:
                raise Cancelled

        with self.assertRaises(Cancelled):
            engine.export(self.job, self.plan, self.destination, progress=stop)
        self.assertFalse(self.destination.exists())

    def test_swapped_preview_is_rejected(self):
        self.prepare()
        path = self.job / "previews/P00001.json"
        row = engine.read(path)
        row["jpg"] = "B.jpeg"
        engine.save(path, row)
        with self.assertRaisesRegex(ValueError, "Mismatched preview"):
            engine.prepare(self.source, self.job)

    def test_changed_album_rows_fail_before_render(self):
        self.prepare()
        path = self.job / "album.json"
        album = engine.read(path)
        album["photos"][0]["id"] = "../changed"
        engine.save(path, album)
        with self.assertRaisesRegex(ValueError, "Album metadata changed"):
            engine.export(self.job, self.plan, self.destination)
        self.assertFalse(self.destination.exists())

    def test_recipe_never_replaces_a_file(self):
        path = self.root / "look.pp3"
        engine.profile(path, ev=0.5)
        before = path.read_bytes()
        with self.assertRaises(FileExistsError):
            engine.profile(path, ev=-2)
        self.assertEqual(path.read_bytes(), before)

    def test_existing_output_folder_during_export_is_preserved(self):
        self.prepare()

        def competitor(done, total, message):
            if done == 1:
                self.destination.mkdir()

        with self.assertRaisesRegex(ValueError, "already exists"):
            engine.export(self.job, self.plan, self.destination, progress=competitor)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_symlinked_output_never_touches_source(self):
        self.prepare()
        try:
            self.destination.symlink_to(self.source / "new", target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks unavailable")
        with self.assertRaises(ValueError):
            engine.export(self.job, self.plan, self.destination)
        self.assertFalse((self.source / "new").exists())

    def test_hard_linked_preview_does_not_truncate_source(self):
        self.prepare()
        original = self.source / "A.JPG"
        before = original.read_bytes()
        thumb = self.job / "previews/P00001.jpg"
        thumb.unlink()
        try:
            os.link(original, thumb)
        except OSError:
            self.skipTest("Hard links unavailable")
        thumb.with_suffix(".json").unlink()
        engine.prepare(self.source, self.job)
        self.assertEqual(before, original.read_bytes())
        self.assertFalse(thumb.samefile(original))

    def test_missing_raw_tool_explains_fix(self):
        (self.source / "C.NEF").touch()
        with patch.object(engine, "_tool", return_value=None), patch.dict(
                os.environ, {"RT_CLI_PATH": str(self.root / "missing")}):
            with self.assertRaisesRegex(ValueError, "RawTherapee"):
                engine.prepare(self.source, self.job)

    def test_bad_embedded_jpeg_falls_back_to_raw(self):
        (self.source / "C.NEF").touch()
        corrupt = subprocess.CompletedProcess([], 0, b"\xff\xd8\xff\xd9", b"")

        def render(src, dst, recipe):
            self.assertEqual(src.name, "C.NEF")
            self.assertTrue(recipe.exists())
            shutil.copyfile(self.source / "B.jpeg", dst)

        with patch.object(engine, "_tool", return_value="exiftool"), \
                patch("curator.subprocess.run", return_value=corrupt), \
                patch.object(engine, "develop", side_effect=render) as develop:
            engine.prepare(self.source, self.job)
            self.assertEqual(develop.call_count, 1)
        self.assertEqual(len(engine.read(self.job / "album.json")["photos"]), 3)

    def test_no_console(self):
        with patch("curator.sys.stdout", None):
            self.prepare()
            engine.export(self.job, self.plan, self.destination)
        self.assertTrue((self.destination / "story").is_dir())

    def test_finder_metadata_in_new_folder(self):
        self.job.mkdir()
        marker = self.job / ".DS_Store"
        marker.write_bytes(b"Finder")
        self.prepare()
        self.assertEqual(marker.read_bytes(), b"Finder")

    def test_mislabelled_input_stops(self):
        Image.new("RGB", (20, 20)).save(self.source / "A.JPG", format="PNG")
        with self.assertRaisesRegex(ValueError, "Expected JPEG"):
            self.prepare()


if __name__ == "__main__":
    unittest.main()
