"""Generate the six-blade Photo Curator mark in all Finder icon sizes."""
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw


def icon():
    scale = 3
    size = 1024 * scale
    canvas = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(canvas)

    def square(radius):
        return tuple(c * scale for c in [512 - radius] * 2 + [512 + radius] * 2)

    def point(r, degrees):
        angle = math.radians(degrees)
        return tuple(round((512 + r * f(angle)) * scale) for f in (math.cos, math.sin))

    draw.rounded_rectangle(square(420), 196 * scale, "#102f2d", "#31524d", 5 * scale)
    draw.ellipse(square(328), "#0d2828", "#2b4846", 4 * scale)
    colors = ["#ff886a", "#ffc391", "#f4e9c8", "#a3dfc7", "#57c9ad", "#289b92"]
    for blade, color in enumerate(colors):
        angle = blade * 60 - 66
        arc = [point(293, angle - 38 + step) for step in range(61)]
        path = [point(123, angle), *arc, point(123, angle + 60)]
        draw.polygon(path, color)
        draw.line(path + [path[0]], "#0d2828", 15 * scale, joint="curve")
    draw.ellipse(square(57), "#fff6d9")
    return canvas


if __name__ == "__main__":
    iconset = Path(sys.argv[1])
    iconset.mkdir()
    image = icon()
    for size in (16, 32, 128, 256, 512):
        for multiplier, suffix in ((1, ""), (2, "@2x")):
            pixels = size * multiplier
            image.resize((pixels, pixels), Image.Resampling.LANCZOS).save(
                iconset / f"icon_{size}x{size}{suffix}.png"
            )
