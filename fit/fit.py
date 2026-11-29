#!/usr/bin/env python3
"""Fit images to an exact screen size for wallpapers, upscaling first when they are too small.

Usage:
  fit cat.jpg                         -> cat_1080x2400.jpg (phone, crop to fill)
  fit beach.jpg --size 4k             -> beach_3840x2160.jpg
  fit art.png --size 1179x2556 --mode blur -m anime
"""
import argparse
import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "upscale"))
import upscale  # noqa: E402  (sibling tool, reused for the AI upscale step)

PRESETS = {"phone": (1080, 2400), "iphone": (1179, 2556), "tablet": (1640, 2360),
           "1080p": (1920, 1080), "1440p": (2560, 1440), "4k": (3840, 2160), "ultrawide": (3440, 1440)}
ALIGN = {"center": (0.5, 0.5), "top": (0.5, 0.0), "bottom": (0.5, 1.0), "left": (0.0, 0.5), "right": (1.0, 0.5)}


def parse_size(value):
    if value.lower() in PRESETS:
        return PRESETS[value.lower()]
    try:
        w, h = (int(x) for x in value.lower().split("x"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"use WIDTHxHEIGHT or one of: {', '.join(PRESETS)}") from None
    if not (16 <= w <= 16384 and 16 <= h <= 16384):
        raise argparse.ArgumentTypeError("width and height must be 16-16384")
    return w, h


def needed_scale(size, target, mode):
    """How much the image must grow so it is not stretched: cover fills both sides, blur fits inside."""
    w, h = size
    k = max(target[0] / w, target[1] / h) if mode == "cover" else min(target[0] / w, target[1] / h)
    return k


def fit_one(im, target, mode, align):
    if mode == "cover":
        return ImageOps.fit(im, target, Image.LANCZOS, centering=ALIGN[align])
    # blur: the whole image, centred on a blurred, darkened cover of itself.
    bg = ImageOps.fit(im, target, Image.LANCZOS).filter(ImageFilter.GaussianBlur(max(target) / 40))
    bg = Image.blend(bg, Image.new(bg.mode, bg.size, "black"), 0.25)
    fg = ImageOps.contain(im, target, Image.LANCZOS)
    bg.paste(fg, ((target[0] - fg.width) // 2, (target[1] - fg.height) // 2))
    return bg


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fit images to an exact screen size (wallpapers).")
    ap.add_argument("inputs", nargs="+", type=Path, help="image files")
    ap.add_argument("--size", type=parse_size, default="phone",
                    help=f"WIDTHxHEIGHT or a preset: {', '.join(f'{k} ({w}x{h})' for k, (w, h) in PRESETS.items())}")
    ap.add_argument("--mode", choices=["cover", "blur"], default="cover",
                    help="cover = crop to fill (default); blur = whole image on a blurred background")
    ap.add_argument("--align", choices=ALIGN, default="center", help="which part to keep when cropping")
    ap.add_argument("-m", "--model", choices=upscale.MODELS, default="photo", help="upscale model if needed")
    ap.add_argument("--no-upscale", action="store_true", help="plain resize instead of AI upscaling")
    ap.add_argument("-o", "--output", type=Path, help="output folder (default: next to input)")
    ap.add_argument("-y", "--overwrite", action="store_true", help="replace existing output files")
    a = ap.parse_args(argv)
    target = a.size

    plan, claimed, failed = [], set(), 0
    for src in a.inputs:
        dst = (a.output or src.parent) / f"{src.stem}_{target[0]}x{target[1]}{src.suffix}"
        if not src.is_file():
            print(f"skip {src}: not found", file=sys.stderr)
            failed += 1
        elif dst.resolve() in claimed or (dst.exists() and not a.overwrite):
            print(f"skip {src}: {dst} exists (use -y to replace)", file=sys.stderr)
            failed += 1
        else:
            claimed.add(dst.resolve())
            plan.append((src, dst))

    with tempfile.TemporaryDirectory() as tmp:
        # Group the images that need AI upscaling by factor, so the model loads once per group.
        sources, groups = [src for src, _ in plan], {}
        for i, src in enumerate(sources):
            with Image.open(src) as im:
                k = needed_scale(ImageOps.exif_transpose(im).size, target, a.mode)
            if k > 1.05 and not a.no_upscale:
                groups.setdefault(min(4, 2 if k <= 2 else 3 if k <= 3 else 4), []).append(i)
        for scale, idxs in groups.items():
            # Numbered copies, so a/cat.jpg and b/cat.jpg cannot collide on the upscaler's cat_x4.png.
            feed = Path(tmp, f"in{scale}")
            feed.mkdir()
            for i in idxs:
                try:
                    os.link(sources[i], feed / f"{i}{sources[i].suffix}")
                except OSError:
                    shutil.copy(sources[i], feed / f"{i}{sources[i].suffix}")
            out = Path(tmp, f"x{scale}")
            log = io.StringIO()  # upscale's own [k/n] lines would confuse progress readers of ours
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                upscale.main([str(feed / f"{i}{sources[i].suffix}") for i in idxs] +
                             ["-s", str(scale), "-m", a.model, "-f", "png", "-o", str(out)])
            for line in log.getvalue().splitlines():
                if "FAIL" in line:
                    print(f"upscale step: {line.split('] ', 1)[-1]}", file=sys.stderr)
            for i in idxs:
                up = out / f"{i}_x{scale}.png"
                if up.exists():  # if upscaling failed, fall back to a plain resize of the original
                    sources[i] = up

        for k, (src, dst) in enumerate(plan, 1):
            try:
                with Image.open(sources[k - 1]) as im:
                    im = ImageOps.exif_transpose(im)
                    icc = im.info.get("icc_profile")
                    out = fit_one(im, target, a.mode, a.align)
                    if dst.suffix.lower() in {".jpg", ".jpeg"} and out.mode != "RGB":
                        out = out.convert("RGB")
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    out.save(dst, quality=95, **({"icc_profile": icc} if icc else {}))
                note = "" if sources[k - 1] == src else " (AI upscaled first)"
                print(f"[{k}/{len(plan)}] {src} -> {dst} ({target[0]}x{target[1]}){note}", flush=True)
            except Exception as e:
                print(f"[{k}/{len(plan)}] FAIL {src}: {e}", file=sys.stderr, flush=True)
                failed += 1
    return 1 if failed or not plan else 0


if __name__ == "__main__":
    sys.exit(main())
