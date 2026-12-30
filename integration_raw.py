"""Run explicitly with python integration_raw.py after installing rawtherapee-cli.

An actual demosaic and two profile-driven exports. No camera files, network,
model account or optional Python packages beyond the project's Pillow dependency.
"""

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageStat

import curator

WIDTH, HEIGHT = 512, 384


def synthetic_dng():
    """Uncompressed 16-bit RGGB mosaic in a single little-endian TIFF/DNG strip."""
    # A neutral horizontal ramp with identical light at every site of a 2x2
    # Bayer cell. Keep headroom for a +1 EV render without clipping.
    row = struct.pack(f"<{WIDTH}H", *(1200 + 72 * (x // 2) for x in range(WIDTH)))
    mosaic = row * HEIGHT
    # D65 XYZ to linear sRGB, represented as signed rational pairs.
    matrix = (32405, -15371, -4985, -9693, 18760, 415, 556, -2040, 10572)
    # Each tuple holds a TIFF tag, type, and payload. Short payloads are inline.
    short = lambda n: struct.pack("<H", n)
    long = lambda n: struct.pack("<I", n)
    tags = [
        (254, 4, long(0)),                  # full-resolution primary image
        (256, 4, long(WIDTH)),
        (257, 4, long(HEIGHT)),
        (258, 3, short(16)),
        (259, 3, short(1)),                # uncompressed
        (262, 3, short(32803)),            # CFA
        (271, 2, b"Photo Curator\0"),
        (272, 2, b"Test sensor\0"),
        (273, 4, long(0)),                 # patched with strip offset below
        (274, 3, short(1)),
        (277, 3, short(1)),
        (278, 4, long(HEIGHT)),
        (279, 4, long(len(mosaic))),
        (284, 3, short(1)),
        (33421, 3, short(2) * 2),
        (33422, 1, bytes([0, 1, 1, 2])),  # RGGB
        (50706, 1, bytes([1, 4, 0, 0])),
        (50707, 1, bytes([1, 1, 0, 0])),
        (50708, 2, b"Photo Curator Test sensor\0"),
        (50710, 1, bytes([0, 1, 2])),
        (50711, 3, short(1)),
        (50714, 3, short(0)),
        (50717, 4, long(65535)),
        (50721, 10, b"".join(struct.pack("<ii", n, 10000) for n in matrix)),
        (50728, 5, struct.pack("<II", 1, 1) * 3),  # AsShotNeutral
        (50778, 3, short(21)),                    # D65
    ]
    type_sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8}
    directory = bytearray(b"II" + short(42) + long(8) + short(len(tags)))
    extra_start = len(directory) + 12 * len(tags) + 4
    extra = bytearray()
    for tag, kind, payload in tags:
        directory += struct.pack("<HHI", tag, kind, len(payload) // type_sizes[kind])
        if tag == 273:
            strip_field = len(directory)
        if len(payload) > 4:
            directory += long(extra_start + len(extra))
            extra += payload + bytes(len(payload) % 2)
        else:
            directory += payload.ljust(4, b"\0")
    directory += long(0)  # end of IFD chain
    struct.pack_into("<I", directory, strip_field, extra_start + len(extra))
    return bytes(directory + extra + mosaic)


class RawDevelopment(unittest.TestCase):
    def test_real_dng_exposure_and_preservation(self):
        print("Renderer:", curator.rt())
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            source = base / "Source photos"
            source.mkdir()
            raw = source / "Gray ramp.dng"
            original = synthetic_dng()
            raw.write_bytes(original)
            modified = raw.stat().st_mtime_ns
            job = base / "Working folder"
            curator.prepare(source, job, target=1)
            album = curator.read(job / "album.json")
            self.assertEqual(len(album["photos"]), 1)
            photo = album["photos"][0]
            self.assertEqual(photo["raw"], raw.name)
            self.assertNotIn("jpg", photo)
            means, sizes = [], []
            for ev in (0, 1):
                plan = base / "plan.json"
                output = base / f"Story EV {ev}"
                pick = {"id": photo["id"], "ev": ev}
                curator.save(plan, {"album": album["album"], "picks": [pick]})
                curator.export(job, plan, output)
                entry, = curator.read(output / "manifest.json")
                image = output / "story" / (entry["id"] + ".jpg")
                self.assertEqual(entry["sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
                with Image.open(image) as rendered:
                    self.assertEqual(rendered.format, "JPEG")
                    # A demosaicer may trim a few border pixels.
                    self.assertGreaterEqual(rendered.width, WIDTH - 32)
                    self.assertGreaterEqual(rendered.height, HEIGHT - 32)
                    sizes.append(rendered.size)
                    gray = rendered.convert("L")
                    w, h = gray.size
                    left = ImageStat.Stat(gray.crop((w // 8, h // 4, w // 4, h * 3 // 4)))
                    right = ImageStat.Stat(gray.crop((w * 3 // 4, h // 4, w * 7 // 8, h * 3 // 4)))
                    self.assertGreater(right.mean[0], left.mean[0] + 10)
                    means.append(ImageStat.Stat(gray).mean[0])
                self.assertEqual(list(source.iterdir()), [raw])
                self.assertEqual(raw.read_bytes(), original)
                self.assertEqual(raw.stat().st_mtime_ns, modified)
            self.assertEqual(sizes[0], sizes[1])
            print(f"Mean JPEG luminance at 0 and +1 EV: {means[0]:.2f}, {means[1]:.2f}")
            self.assertGreater(means[1], means[0] + 5, "Exposure did not brighten the RAW")


if __name__ == "__main__":
    unittest.main(verbosity=2)
