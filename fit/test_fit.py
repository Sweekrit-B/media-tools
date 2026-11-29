#!/usr/bin/env python3
"""Checks for fit.py, with a stand-in for the GPU upscaler. Run: fit/test_fit.py"""
import tempfile
from pathlib import Path

from PIL import Image

import fit

FAKE_BIN = Path(__file__).resolve().parent.parent / "upscale/fake_esrgan.py"  # stand-in for the GPU binary

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    fit.upscale.BIN = FAKE_BIN

    # Big landscape photo -> phone, crop to fill. Left half red, right half blue; align=left keeps red.
    big = Image.new("RGB", (4000, 2000), "red")
    big.paste((0, 0, 255), (2000, 0, 4000, 2000))
    big.save(d / "land.png")
    assert fit.main([str(d / "land.png"), "--align", "left"]) == 0
    out = Image.open(d / "land_1080x2400.png")
    assert out.size == (1080, 2400) and out.getpixel((540, 1200))[0] > 200

    # blur mode keeps the whole image: both colours visible in the middle row.
    assert fit.main([str(d / "land.png"), "--size", "1440p", "--mode", "blur"]) == 0
    out = Image.open(d / "land_2560x1440.png")
    assert out.size == (2560, 1440)
    assert out.getpixel((700, 720))[0] > 200 and out.getpixel((1860, 720))[2] > 200

    # Too small: goes through the (fake) AI upscaler first, then lands on the exact size.
    Image.new("RGB", (300, 150), "green").save(d / "tiny.jpg")
    assert fit.main([str(d / "tiny.jpg"), "--size", "1920x1080"]) == 0
    assert Image.open(d / "tiny_1920x1080.jpg").size == (1920, 1080)

    # Two different small photos with the same name: each keeps its own pixels through the upscaler.
    for sub, colour in (("a", (255, 0, 0)), ("b", (0, 0, 255))):
        (d / sub).mkdir()
        im = Image.new("RGB", (300, 200), colour)
        im.putpixel((0, 0), (128, 128, 128))  # not one solid colour, or the upscaler refuses it as blank
        im.save(d / sub / "cat.png")
    assert fit.main([str(d / "a/cat.png"), str(d / "b/cat.png"), "--size", "1080p"]) == 0
    assert Image.open(d / "a/cat_1920x1080.png").getpixel((960, 540))[0] > 200
    assert Image.open(d / "b/cat_1920x1080.png").getpixel((960, 540))[2] > 200

    # Existing output is kept without -y; bad sizes are refused.
    assert fit.main([str(d / "tiny.jpg"), "--size", "1920x1080"]) == 1
    for bad in ("12x12", "wide", "1920"):
        try:
            fit.main([str(d / "tiny.jpg"), "--size", bad])
            raise AssertionError(f"accepted --size {bad}")
        except SystemExit:
            pass

print("all fit tests passed")
