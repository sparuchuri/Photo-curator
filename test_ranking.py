"""Self-contained visual curation tests. No network, external renderer, or model."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

import curator
import ranking
from story import Story


def fixture():
    """Distinct shapes and high-frequency detail against a low-key background."""
    image = Image.new("RGB", (320, 220), (25, 34, 56))
    pen = ImageDraw.Draw(image)
    for i in range(8):
        pen.ellipse((i*37, 40+i*9, 50+i*37, 120+i*9), fill=(230, 180-i*8, 15))
    return image


class LocalAnalysis(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "Pictures"
        self.src.mkdir()

    def album(self, images):
        for i, image in enumerate(images):
            image.save(self.src/f"{i:03}.jpg", quality=92)
        job = self.root/"Workspace"
        curator.prepare(self.src, job)
        return Story(job)

    def test_across_pages_and_global_exact_matches(self):
        main = fixture()
        others = [Image.new("RGB", main.size, (i*5, 90, 160)) for i in range(40)]
        images = others[:11] + [main, ImageEnhance.Brightness(main).enhance(1.05)]
        images.extend(others[11:] + [main])
        album = self.album(images)
        events = []
        frames = ranking.analyze(album, progress=lambda *args: events.append(args))
        self.assertEqual([f["id"] for f in frames], album.ids)
        self.assertEqual([i for i, _, _ in events], list(range(len(images)+1)))
        self.assertTrue(all(total == len(images) and msg for _, total, msg in events))
        self.assertEqual(frames[11]["group"], frames[12]["group"])
        self.assertEqual(frames[11]["group"], frames[-1]["group"])
        self.assertEqual(len(ranking.choose(frames, 99)), 41)
        for f in frames:
            self.assertIsInstance(f["scene"], int)
            self.assertIsInstance(f["group"], int)
            self.assertIsInstance(f["score"], int)
            self.assertTrue(0 <= f["score"] <= 100)
            self.assertTrue(-1 <= f["ev"] <= 1)
            for k in ["contrast", "saturation"]:
                self.assertIsInstance(f[k], int)
                self.assertTrue(-10 <= f[k] <= 10)

    def test_capture_gaps_and_folder_boundaries(self):
        image = fixture()
        album = self.album([image, ImageEnhance.Brightness(image).enhance(1.05),
                            ImageOps.mirror(image), image])
        for row, stamp in zip(album.rows.values(),
                              ["2023:06:15 23:54:00", "2023:06:16 00:34:20", "bad date", ""]):
            row["date"] = stamp
        album.rows[album.ids[-1]]["jpg"] = "next/last.jpg"
        a, b, c, d = ranking.analyze(album)
        self.assertNotEqual(a["group"], b["group"])
        self.assertNotEqual(a["scene"], b["scene"])
        self.assertGreater(d["scene"], c["scene"])
        self.assertEqual(a["group"], d["group"])

    def test_distinct_layout_same_histogram_and_aspect_ratio(self):
        shape = fixture()
        frames = ranking.analyze(self.album([shape, ImageOps.mirror(shape),
                                            shape.transpose(Image.Transpose.ROTATE_90)]))
        self.assertEqual(len(set(f["group"] for f in frames)), 3)

    def test_sharpness_and_exposure_direction(self):
        image = fixture()
        frames = ranking.analyze(self.album([image, image.filter(ImageFilter.GaussianBlur(4)),
                                            Image.new("L", (160, 120), 27),
                                            Image.new("L", (160, 120), 230)]))
        sharp, soft, dark, bright = frames
        self.assertGreater(sharp["score"], soft["score"])
        self.assertGreater(sharp["score"], dark["score"])
        self.assertGreater(dark["ev"], 0)
        self.assertLess(bright["ev"], 0)
        self.assertEqual(dark["saturation"], 0)

    def test_cancel_and_preview_integrity(self):
        album = self.album([fixture(), fixture()])
        last = album.preview(album.ids[-1])
        last.write_bytes(b"bad preview")

        def cancel(n, total, msg):
            if n == 1:
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            ranking.analyze(album, progress=cancel)
        with self.assertRaises(ValueError):
            ranking.analyze(album)

    def test_proofs_correct_extremes_and_leave_normal_tones_unchanged(self):
        pick = {"id": "P00001", "ev": .2, "contrast": 2, "saturation": 1, "group": 1}
        old = deepcopy(pick)
        path = self.root / "proof.jpg"

        def run(value):
            Image.new("L", (80, 80), value).save(path)
            return ranking.refine(pick, path)

        self.assertEqual(run(128), {"ev": .2, "contrast": 2, "saturation": 1})
        self.assertGreater(run(0)["ev"], pick["ev"])
        self.assertLess(run(255)["ev"], pick["ev"])
        split = Image.new("L", (80, 80), 255)
        split.paste(0, (0, 0, 40, 80))
        split.save(path)
        correction = ranking.refine(pick, path)
        self.assertLess(correction["contrast"], pick["contrast"])
        self.assertEqual(correction["ev"], pick["ev"])
        self.assertEqual(pick, old)

    def test_proof_limits_and_no_silent_missing_input(self):
        path = self.root / "proof.jpg"
        with self.assertRaises(FileNotFoundError):
            ranking.refine({}, path)
        Image.new("RGB", (100, 100), (255, 0, 0)).save(path)
        self.assertLess(ranking.refine({}, path)["saturation"], 0)
        self.assertEqual(ranking.refine({"ev": 3, "saturation": -30, "contrast": 30}, path),
                         {"ev": 1., "contrast": 10, "saturation": -10})


class Selection(unittest.TestCase):
    def test_latest_scores_resolve_duplicate_winners_and_order(self):
        frames = [dict(id=n, score=80, group=n, scene=1) for n in range(5)]
        frames[4]["group"] = 0
        self.assertEqual([f["id"] for f in ranking.choose(frames, 75)], [0, 1, 2, 3])
        frames[4]["score"] = 100
        self.assertEqual([f["id"] for f in ranking.choose(frames, 75)], [1, 2, 3, 4])
        self.assertEqual(ranking.choose(frames, 1), [frames[4]])
        self.assertEqual(ranking.choose(frames, 0), [])
        self.assertEqual(ranking.choose([], 50), [])

    def test_long_album_is_deterministic_and_covers_all_chapters(self):
        frames = [dict(id=n, score=82 if n < 800 else 68, group=n, scene=n//100)
                  for n in range(1000)]
        original = deepcopy(frames)
        picks = ranking.choose(frames, 75)
        self.assertEqual(len(picks), 75)
        self.assertEqual(len(set(p["group"] for p in picks)), 75)
        self.assertEqual(picks, sorted(picks, key=lambda p: p["id"]))
        self.assertEqual(set(p["scene"] for p in picks), set(range(10)))
        self.assertEqual(ranking.choose(frames, 75), picks)
        picks[0]["ev"] = .8
        self.assertEqual(frames, original)

    def test_even_temporal_coverage_with_no_scene_changes(self):
        frames = [dict(id=n, score=70, group=n, scene=1) for n in range(1000)]
        picks = ranking.choose(frames, 50)
        bins = Counter(p["id"]//100 for p in picks)
        self.assertEqual(len(bins), 10)
        self.assertGreaterEqual(min(bins.values()), 2)

    def test_scene_diversity_does_not_force_technical_failures(self):
        frames = [dict(id=n, score=80, group=n, scene=1) for n in range(30)]
        frames += [dict(id=30, score=73, group=30, scene=2),
                   dict(id=31, score=0, group=31, scene=3)]
        self.assertEqual([f["scene"] for f in ranking.choose(frames, 2)], [1, 2])


if __name__ == "__main__":
    unittest.main()
