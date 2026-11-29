#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["rembg>=2.0.60", "onnxruntime>=1.18", "pillow>=11.2"]
# ///
"""Checks for cutout.py with the real model (downloads about 170 MB once). Run: cutout/test_cutout.py"""
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

import cutout

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    # A dark ball on a pale, even backdrop: the ball should stay, the backdrop should go.
    im = Image.new("RGB", (400, 300), (235, 232, 225))
    ImageDraw.Draw(im).ellipse((130, 80, 270, 220), fill=(180, 40, 40), outline=(90, 20, 20), width=6)
    im.save(d / "ball.jpg")

    assert cutout.main([str(d / "ball.jpg")]) == 0
    out = Image.open(d / "ball_cutout.png")
    assert out.mode == "RGBA" and out.size == (400, 300)
    a = out.getchannel("A")
    assert a.getpixel((200, 150)) > 200, "ball centre was removed"
    assert a.getpixel((20, 20)) < 50 and a.getpixel((380, 280)) < 50, "backdrop was kept"

    # --bg flattens onto a colour.
    assert cutout.main([str(d / "ball.jpg"), "--bg", "#0000ff", "-o", str(d / "flat")]) == 0
    flat = Image.open(d / "flat" / "ball_cutout.png")
    assert flat.mode == "RGB" and flat.getpixel((20, 20))[2] > 200

    # Existing output kept without -y; bad colour refused; missing file reported.
    assert cutout.main([str(d / "ball.jpg")]) == 1
    try:
        cutout.main([str(d / "ball.jpg"), "--bg", "notacolour"])
        raise AssertionError("accepted a bad colour")
    except SystemExit:
        pass
    assert cutout.main([str(d / "missing.jpg")]) == 1

print("all cutout tests passed")
