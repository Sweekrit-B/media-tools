#!/usr/bin/env python3
"""Upscale images with Real-ESRGAN (ncnn/Vulkan build).

Usage:
  upscale photo.jpg                      -> photo_x4.jpg
  upscale art.png -m anime -s 2 -f webp  -> art_x2.webp
  upscale ~/Pictures/folder -o out/      -> every image in folder, into out/
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
BIN = HERE / "vendor/re/realesrgan-ncnn-vulkan"
MODELS = {"photo": "realesrgan-x4plus", "anime": "realesrgan-x4plus-anime"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def collect(paths):
    for p in map(Path, paths):
        if p.is_dir():
            yield from sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTS)
        elif p.is_file():
            yield p
        else:
            print(f"skip: {p} not found", file=sys.stderr)


def upscale_one(src, dst, model, scale, max_size, quality):
    with Image.open(src) as im:
        w, h = im.size
        ex = im.convert("RGBA").getextrema()
    # Fully transparent or single-colour inputs (e.g. an empty <canvas> saved from a web page).
    if ex[3][1] == 0 or all(lo == hi for lo, hi in ex):
        raise RuntimeError("input image is blank (fully transparent or one solid colour); re-download the original")
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "out.png"
        # Both models are native 4x; smaller scales are a Lanczos downscale of the 4x result.
        r = subprocess.run(
            [BIN, "-i", src, "-o", raw, "-n", MODELS[model], "-s", "4", "-m", HERE / "vendor/re/models"],
            capture_output=True, text=True,
        )
        if r.returncode != 0 or not raw.exists():
            raise RuntimeError(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "upscaler failed")
        with Image.open(raw) as im:
            target = (w * scale, h * scale)
            if max_size and max(target) > max_size:
                k = max_size / max(target)
                target = (max(1, round(target[0] * k)), max(1, round(target[1] * k)))
            if im.size != target:
                im = im.resize(target, Image.LANCZOS)
            if dst.suffix.lower() in {".jpg", ".jpeg"} and im.mode != "RGB":
                im = im.convert("RGB")  # JPEG has no alpha channel
            dst.parent.mkdir(parents=True, exist_ok=True)
            im.save(dst, quality=quality)
    return target


def main(argv=None):
    ap = argparse.ArgumentParser(description="Upscale images with Real-ESRGAN.")
    ap.add_argument("inputs", nargs="+", help="image files and/or folders")
    ap.add_argument("-s", "--scale", type=int, choices=[2, 3, 4], default=4)
    ap.add_argument("-m", "--model", choices=MODELS, default="photo",
                    help="photo = real-world images, anime = drawings/art/screenshots")
    ap.add_argument("-f", "--format", choices=["png", "jpg", "webp"],
                    help="output format (default: same as input)")
    ap.add_argument("-o", "--output", type=Path,
                    help="output file (single input) or folder (default: next to input)")
    ap.add_argument("--max-size", type=int, help="cap the longest output edge, in pixels")
    ap.add_argument("-q", "--quality", type=int, default=95, help="jpg/webp quality (default 95)")
    a = ap.parse_args(argv)

    if not BIN.exists():
        sys.exit(f"error: {BIN} missing. Run install.sh first.")
    files = list(collect(a.inputs))
    if not files:
        sys.exit("error: no images found")
    single_file_out = a.output and len(files) == 1 and a.output.suffix

    failed = 0
    for i, src in enumerate(files, 1):
        ext = "." + a.format if a.format else src.suffix
        name = f"{src.stem}_x{a.scale}{ext}"
        dst = a.output if single_file_out else (a.output or src.parent) / name
        if dst.resolve() == src.resolve():
            print(f"[{i}/{len(files)}] skip {src}: output would overwrite input", file=sys.stderr)
            failed += 1
            continue
        try:
            size = upscale_one(src, dst, a.model, a.scale, a.max_size, a.quality)
            print(f"[{i}/{len(files)}] {src} -> {dst} ({size[0]}x{size[1]})")
        except Exception as e:
            print(f"[{i}/{len(files)}] FAIL {src}: {e}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
