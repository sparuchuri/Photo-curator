"""Offline, deterministic curation using only decoded previews and capture times.

The local score estimates technical quality. It deliberately does not attempt to
infer people, emotion or the meaning of a scene. A caller can replace scores
with editorial ratings before choose(), including for frames in a burst.
"""
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime
import hashlib
from math import log2, sqrt
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat


def _clamp(value, low, high):
    return min(high, max(low, value))


def _sample(path):
    # Use the same scale for sharpness across cameras. Draft decoding also
    # bounds memory when refining a large full-resolution proof.
    with Image.open(path) as image:
        image.draft("RGB", (400, 400))
        image.thumbnail((400, 400), Image.Resampling.LANCZOS)
        return ImageOps.exif_transpose(image).convert("RGB")


@dataclass
class _Tones:
    mid: int
    spread: int
    blacks: float
    whites: float
    saturation: float


def _tones(image):
    light = image.convert("L")
    hist = light.histogram()
    n = sum(hist)

    def percentile(fraction):
        seen = 0
        for i, count in enumerate(hist):
            seen += count
            if seen >= n * fraction:
                return i
        return 255

    saturation = ImageStat.Stat(image.convert("HSV").getchannel("S")).mean[0]
    return _Tones(percentile(.5), percentile(.98) - percentile(.02),
                  sum(hist[:6])/n, sum(hist[249:])/n, saturation)


def _score(image, tone):
    # Capped detail and contrast rewards avoid chasing noise or hard clipping.
    grey = image.convert("L")
    high_pass = ImageChops.difference(grey, grey.filter(ImageFilter.BoxBlur(1)))
    detail = ImageStat.Stat(high_pass).rms[0]
    mid_penalty = max(0, abs(tone.mid - 122) - 46) * .27
    clip_penalty = 36 * min(1, tone.whites * 4 + tone.blacks * 2)
    score = (38 + 32 * min(1, detail / 8) + 24 * min(1, tone.spread / 165)
             - mid_penalty - clip_penalty)
    return round(_clamp(score, 0, 100))


def _edits(ev, contrast, saturation):
    return {
        "ev": round(_clamp(ev, -1., 1.), 1),
        "contrast": round(_clamp(contrast, -10, 10)),
        "saturation": round(_clamp(saturation, -10, 10)),
    }


def _starting_point(tone):
    # Avoid lifting backlit subjects into clipped skies. Do not turn low-key
    # scenes into daylight or tint monochrome photos.
    if tone.mid < 92 and tone.whites < .01:
        ev = min(.5, (92 - tone.mid) / 120)
    elif tone.mid > 164 and tone.blacks < .02:
        ev = -min(.5, (tone.mid - 164) / 150)
    else:
        ev = 0.
    contrast = -4 if tone.spread > 235 else 3 if 25 < tone.spread < 135 else 0
    saturation = -3 if tone.saturation > 155 else 2 if 12 < tone.saturation < 55 else 0
    return _edits(ev, contrast, saturation)


def refine(pick, proof_path):
    """Adjust the actual developed JPEG once, returning only the three controls.

    Restrict changes to obvious exposure or clipping problems. A proof can
    differ markedly from the camera JPEG used for the initial selection.
    """
    tone = _tones(_sample(proof_path))
    ev = pick.get("ev", 0)
    contrast = pick.get("contrast", 0)
    saturation = pick.get("saturation", 0)
    if tone.whites > .02 and tone.blacks > .04:
        contrast -= 4
    elif tone.whites > .02 or (tone.mid > 195 and tone.blacks < .01):
        ev -= .2
        contrast -= 2
    elif tone.blacks > .06 or (tone.mid < 65 and tone.whites < .01):
        if tone.whites < .01:
            ev += .2
        contrast -= 2
    if tone.saturation > 165:
        saturation -= 2
    return _edits(ev, contrast, saturation)


def _time(row):
    value = str(row.get("date", ""))
    try:
        # Compare camera-local wall times even when some frames omit a zone.
        clock = datetime.fromisoformat(value[:10].replace(":", "-") + value[10:19])
        return clock.replace(tzinfo=None)
    except ValueError:
        return None


@dataclass
class _Layout:
    ratio: float
    colors: bytes
    light: bytes
    mean: float
    deviation: float


def _layout(image):
    # Tiny color and luminance grids preserve spatial relationships.
    colors = image.resize((4, 4), Image.Resampling.BOX).tobytes()
    grey = image.convert("L").resize((24, 24), Image.Resampling.BILINEAR)
    stats = ImageStat.Stat(grey)
    return _Layout(image.width / image.height, colors, grey.tobytes(),
                   stats.mean[0], stats.stddev[0])


def _color_gap(a, b):
    return sum(abs(x-y) for x, y in zip(a.colors, b.colors)) / len(a.colors)


def _similar(a, b):
    # Low-detail frames are especially easy to conflate. Only group exact
    # matches in those cases. Require both shape and color agreement elsewhere.
    if (min(a.deviation, b.deviation) < 11 or abs(a.ratio/b.ratio-1) > .025
            or abs(a.mean-b.mean) > 16 or _color_gap(a, b) > 14):
        return False
    squared = sum((x-y)**2 for x, y in zip(a.light, b.light)) / len(a.light)
    error = sqrt(max(0, squared - (a.mean-b.mean)**2))
    return error < min(11, .22 * min(a.deviation, b.deviation))


def analyze(album, progress=None):
    """Read verified previews in story order. The callback may cancel by raising.

    Group identical preview files anywhere. Compare near shots with up to 24
    recent group anchors independent of contact-sheet boundaries. Anchors stay
    fixed so a slow pan does not collapse into a single shot through chaining.
    """
    count = len(album.ids)
    if progress:
        progress(0, count, "Analyzing photos")
    frames = []
    exact = {}
    anchors = deque(maxlen=24)
    previous = None
    scene = 1
    for i, ident in enumerate(album.ids, start=1):
        path = album.preview(ident)
        row = album.rows[ident]
        taken = _time(row)
        folder = Path(row.get("jpg") or row.get("raw") or "").parent
        image = _sample(path)
        tone = _tones(image)
        layout = _layout(image)
        digest = row.get("preview_sha") or hashlib.sha256(path.read_bytes()).hexdigest()
        group = exact.get(digest)
        if group is None:
            for saved, when, ref in reversed(anchors):
                if taken and when and abs((taken-when).total_seconds()) > 90:
                    continue
                if _similar(layout, ref):
                    group = saved
                    break
            if group is None:
                group = i
                anchors.append((group, taken, layout))
            exact[digest] = group

        if previous:
            last_time, last_folder, last_layout = previous
            gap = (taken-last_time).total_seconds() if taken and last_time else 0
            if (gap >= 1200 or last_folder != folder or _color_gap(layout, last_layout) > 46):
                scene += 1
        previous = taken, folder, layout
        frames.append(dict(id=ident, scene=scene, group=group, score=_score(image, tone),
                           **_starting_point(tone)))
        if progress:
            progress(i, count, f"Analyzing photos · {ident}")
    return frames


def choose(frames, target):
    """Keep one winner per group, balance scenes, then restore capture order.

    Selection uses current scores, a diminishing scene bonus and a proximity
    penalty. Soft weights let excellent frames outweigh coverage. Distances
    count distinct shots so one huge burst cannot dominate timeline coverage.
    The greedy pass takes O(groups * target) time and O(groups) memory.
    """
    best = {}
    for index, frame in enumerate(frames):
        group = frame["group"]
        if group not in best or frame["score"] > best[group][1]["score"]:
            best[group] = index, frame
    if target <= 0 or not best:
        return []
    candidates = [f for _, f in sorted(best.values())]
    if target >= len(candidates):
        return [dict(f) for f in candidates]

    count = len(candidates)
    spacing = count / target
    nearest = [count] * count
    scenes = Counter()
    remaining = set(range(count))

    def utility(index):
        shot = candidates[index]
        frequency = scenes[shot["scene"]]
        diversity = 16 / (1 + frequency) - 4 * log2(1 + frequency)
        proximity = 15 * max(0., 1 - nearest[index] / spacing)
        return shot["score"] + diversity - proximity, nearest[index], -index

    for _ in range(target):
        winner = max(remaining, key=utility)
        remaining.remove(winner)
        scenes[candidates[winner]["scene"]] += 1
        for index in remaining:
            nearest[index] = min(nearest[index], abs(winner-index))
    return [dict(f) for i,f in enumerate(candidates) if i not in remaining]
