#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow>=11.2", "pillow-heif>=0.18"]
# ///
"""Round-trip checks for imgconvert. Run: ./test_imgconvert.py"""
import tempfile
from pathlib import Path

from PIL import Image

import imgconvert as ic

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    # Opaque photo-like source with EXIF orientation 6 (rotate 90 CW), as iPhones write.
    src = d / "photo.png"
    im = Image.new("RGB", (40, 20), (200, 30, 30))
    exif = Image.Exif()
    exif[0x0112] = 6
    im.save(src, exif=exif.tobytes())

    for fmt in ic.FORMATS:
        out = d / f"photo.{fmt}"
        if fmt == "png":  # source is PNG; convert a copy so the output path differs
            out = d / "copy.png"
            assert ic.main([str(src), "-f", fmt, "-o", str(out)]) == 0
            with Image.open(out) as o:
                assert o.size == (20, 40), o.size
            continue
        assert ic.main([str(src), "-f", fmt]) == 0, fmt
        with Image.open(out) as o:
            assert o.size == (20, 40), (fmt, o.size)  # rotation applied
            assert o.getexif().get(0x0112, 1) == 1, fmt  # and not applied twice

    # HEIC back to JPG.
    assert ic.main([str(d / "photo.heic"), "-f", "jpg", "-o", str(d / "back.jpg")]) == 0
    with Image.open(d / "back.jpg") as o:
        r, g, b = o.getpixel((10, 20))
        assert r > 150 and g < 80 and b < 80, (r, g, b)

    # Transparent PNG to JPG is flattened onto white.
    clear = d / "clear.png"
    Image.new("RGBA", (8, 8), (0, 0, 0, 0)).save(clear)
    assert ic.main([str(clear), "-f", "jpg"]) == 0
    assert Image.open(d / "clear.jpg").getpixel((4, 4)) >= (250, 250, 250)

    # Parallel batch: two inputs that map to the same output name; only the first is written.
    Image.new("RGB", (8, 8), "blue").save(d / "twin.png")
    Image.new("RGB", (8, 8), "green").save(d / "twin.bmp")
    assert ic.main([str(d / "twin.png"), str(d / "twin.bmp"), "-f", "webp"]) == 1
    assert Image.open(d / "twin.webp").convert("RGB").getpixel((4, 4))[2] > 200  # blue, from twin.png

    # Existing output is not overwritten without -y.
    assert ic.main([str(clear), "-f", "jpg"]) == 1
    assert ic.main([str(clear), "-f", "jpg", "-y"]) == 0

print("all imgconvert tests passed")
