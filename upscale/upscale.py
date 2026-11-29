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
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
BIN = HERE / "vendor/re/realesrgan-ncnn-vulkan"
MODELS = {"photo": "realesrgan-x4plus", "anime": "realesrgan-x4plus-anime"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
BIN_READS = {".png", ".jpg", ".jpeg", ".webp"}  # everything else goes through a temporary PNG
GPU_LOCK = threading.Lock()


def collect(paths):
    for p in map(Path, paths):
        if p.is_dir():
            yield from sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTS)
        elif p.is_file():
            yield p
        else:
            print(f"skip: {p} not found", file=sys.stderr)


def upscale_one(src, dst, model, scale, max_size, quality):
    with tempfile.TemporaryDirectory() as tmp, Image.open(src) as orig:
        icc = orig.info.get("icc_profile")
        # The binary ignores EXIF orientation, so phone photos are turned upright first.
        im = ImageOps.exif_transpose(orig)
        w, h = im.size
        ex = im.convert("RGBA").getextrema()
        # Fully transparent or single-colour inputs (e.g. an empty <canvas> saved from a web page).
        if ex[3][1] == 0 or all(lo == hi for lo, hi in ex):
            raise RuntimeError("input image is blank (fully transparent or one solid colour); re-download the original")
        feed = src
        if orig.getexif().get(0x0112, 1) != 1 or src.suffix.lower() not in BIN_READS:
            feed = Path(tmp) / "in.png"
            im.save(feed)
        raw = Path(tmp) / "out.png"
        # Both models are native 4x; smaller scales are a Lanczos downscale of the 4x result.
        with GPU_LOCK:  # one model run at a time: each sizes its tiles to all of the GPU's memory
            r = subprocess.run(
                [BIN, "-i", feed, "-o", raw, "-n", MODELS[model], "-s", "4", "-m", HERE / "vendor/re/models"],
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
            im.save(dst, quality=quality, **({"icc_profile": icc} if icc else {}))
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
    ap.add_argument("-y", "--overwrite", action="store_true", help="replace existing output files")
    a = ap.parse_args(argv)

    if not BIN.exists():
        sys.exit(f"error: {BIN} missing. Run install.sh first.")
    files = list(collect(a.inputs))
    if not files:
        sys.exit("error: no images found")
    single_file_out = a.output and len(files) == 1 and a.output.suffix

    failed, jobs, claimed = 0, {}, set()
    # Threads, not processes: the GPU step is serialised by GPU_LOCK, and Pillow releases
    # the GIL while decoding, resizing and saving, so those overlap with the next image's GPU run.
    with ThreadPoolExecutor(max_workers=min(len(files), 4)) as pool:
        for src in files:
            ext = "." + a.format if a.format else src.suffix
            dst = a.output if single_file_out else (a.output or src.parent) / f"{src.stem}_x{a.scale}{ext}"
            if dst.resolve() == src.resolve():
                print(f"skip {src}: output would overwrite input", file=sys.stderr)
                failed += 1
                continue
            if dst.resolve() in claimed or (dst.exists() and not a.overwrite):
                print(f"skip {src}: {dst} exists (use -y to replace)", file=sys.stderr)
                failed += 1
                continue
            claimed.add(dst.resolve())
            jobs[pool.submit(upscale_one, src, dst, a.model, a.scale, a.max_size, a.quality)] = (src, dst)
        for k, fut in enumerate(as_completed(jobs), 1):
            src, dst = jobs[fut]
            try:
                w, h = fut.result()
                print(f"[{k}/{len(jobs)}] {src} -> {dst} ({w}x{h})", flush=True)
            except Exception as e:
                print(f"[{k}/{len(jobs)}] FAIL {src}: {e}", file=sys.stderr, flush=True)
                failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
