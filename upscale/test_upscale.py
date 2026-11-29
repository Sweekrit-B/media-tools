#!/usr/bin/env python3
"""Checks for upscale.py with a stand-in for the GPU binary. Run: upscale/test_upscale.py"""
import tempfile
from pathlib import Path

from PIL import Image, ImageCms

import upscale as up

FAKE_BIN = Path(__file__).resolve().parent / "fake_esrgan.py"  # stand-in for the GPU binary

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    up.BIN = FAKE_BIN

    def photo(name, size=(80, 40), **save):
        im = Image.new("RGB", size, (200, 50, 50))
        im.putpixel((0, 0), (255, 255, 255))
        im.save(d / name, **save)
        return d / name

    # Phone photo stored landscape with orientation 6 must come out portrait, colour profile kept.
    exif = Image.Exif()
    exif[0x0112] = 6
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    src = photo("phone.jpg", exif=exif.tobytes(), icc_profile=icc)
    assert up.main([str(src), "-s", "2"]) == 0
    with Image.open(d / "phone_x2.jpg") as o:
        assert o.size == (80, 160), o.size
        assert o.info.get("icc_profile") == icc

    # TIFF is not readable by the real binary; it must still work.
    assert up.main([str(photo("scan.tif")), "-s", "3"]) == 0
    assert Image.open(d / "scan_x3.tif").size == (240, 120)

    # Existing output is kept unless -y.
    before = (d / "phone_x2.jpg").stat().st_mtime_ns
    assert up.main([str(src), "-s", "2"]) == 1
    assert (d / "phone_x2.jpg").stat().st_mtime_ns == before
    assert up.main([str(src), "-s", "2", "-y"]) == 0

    # Blank input is refused and writes nothing.
    Image.new("RGBA", (30, 30), (0, 0, 0, 0)).save(d / "blank.png")
    assert up.main([str(d / "blank.png")]) == 1
    assert not (d / "blank_x4.png").exists()

    # A batch with one blank file: the rest still finish, exit code reports the failure.
    for i in range(3):
        photo(f"batch{i}.png", (10 + i, 10))
    Image.new("RGB", (9, 9), "white").save(d / "batch-blank.png")
    files = [str(d / f"batch{i}.png") for i in range(3)] + [str(d / "batch-blank.png")]
    assert up.main(files + ["-s", "2"]) == 1
    assert [Image.open(d / f"batch{i}_x2.png").size for i in range(3)] == [(20, 20), (22, 20), (24, 20)]

    # --max-size caps the longest edge.
    assert up.main([str(photo("wide.png", (100, 20))), "--max-size", "200"]) == 0
    assert Image.open(d / "wide_x4.png").size == (200, 40)

print("all upscale tests passed")
