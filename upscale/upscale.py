#!/usr/bin/env python3
"""Upscale images with Real-ESRGAN (ncnn/Vulkan build).

Usage:
  upscale photo.jpg                      -> photo_x4.jpg
  upscale art.png -m anime -s 2 -f webp  -> art_x2.webp
  upscale ~/Pictures/folder -o out/      -> every image in folder, into out/
"""
import argparse
import os
import shutil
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


def collect(paths):
    for p in map(Path, paths):
        if p.is_dir():
            yield from sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTS)
        elif p.is_file():
            yield p
        else:
            print(f"skip: {p} not found", file=sys.stderr)


def prepare(src, feed_dir, idx):
    """Check one input and place it in feed_dir for the batch run. Returns (upright size, ICC profile)."""
    with Image.open(src) as orig:
        icc = orig.info.get("icc_profile")
        # The binary ignores EXIF orientation, so phone photos are turned upright first.
        im = ImageOps.exif_transpose(orig)
        ex = im.convert("RGBA").getextrema()
        # Fully transparent or single-colour inputs (e.g. an empty <canvas> saved from a web page).
        if ex[3][1] == 0 or all(lo == hi for lo, hi in ex):
            raise RuntimeError("input image is blank (fully transparent or one solid colour); re-download the original")
        if orig.getexif().get(0x0112, 1) != 1 or src.suffix.lower() not in BIN_READS:
            im.save(feed_dir / f"{idx:05d}.png")
        else:
            feed = feed_dir / f"{idx:05d}{src.suffix.lower()}"
            try:
                os.link(src, feed)  # the binary skips symlinks; a hard link costs no copy
            except OSError:
                shutil.copy(src, feed)
        return im.size, icc


def finish(raw, dst, size, scale, max_size, quality, icc):
    """Resize the 4x model output to the requested scale and save it."""
    with Image.open(raw) as im:
        target = (size[0] * scale, size[1] * scale)
        if max_size and max(target) > max_size:
            k = max_size / max(target)
            target = (max(1, round(target[0] * k)), max(1, round(target[1] * k)))
        # Both models are native 4x; smaller scales are a Lanczos downscale of the 4x result.
        if im.size != target:
            im = im.resize(target, Image.LANCZOS)
        if dst.suffix.lower() in {".jpg", ".jpeg"} and im.mode != "RGB":
            im = im.convert("RGB")  # JPEG has no alpha channel
        dst.parent.mkdir(parents=True, exist_ok=True)
        im.save(dst, quality=quality, **({"icc_profile": icc} if icc else {}))
    raw.unlink()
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

    plan, claimed, failed = [], set(), 0
    for src in files:
        ext = "." + a.format if a.format else src.suffix
        dst = a.output if single_file_out else (a.output or src.parent) / f"{src.stem}_x{a.scale}{ext}"
        if dst.resolve() == src.resolve():
            print(f"skip {src}: output would overwrite input", file=sys.stderr)
            failed += 1
        elif dst.resolve() in claimed or (dst.exists() and not a.overwrite):
            print(f"skip {src}: {dst} exists (use -y to replace)", file=sys.stderr)
            failed += 1
        else:
            claimed.add(dst.resolve())
            plan.append((src, dst))
    if not plan:
        return 1

    n, done, lock = len(plan), 0, threading.Lock()

    def report(src, msg, ok=True):
        nonlocal done, failed
        with lock:
            done += 1
            failed += not ok
            print(f"[{done}/{n}] {msg}" if ok else f"[{done}/{n}] FAIL {src}: {msg}",
                  file=sys.stdout if ok else sys.stderr, flush=True)

    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=4) as pool:
        feed_dir, out_dir = Path(tmp, "in"), Path(tmp, "out")
        feed_dir.mkdir()
        out_dir.mkdir()
        ready = {}  # feed index -> (src, dst, size, icc)
        for idx, fut in [(i, pool.submit(prepare, src, feed_dir, i)) for i, (src, _) in enumerate(plan)]:
            src, dst = plan[idx]
            try:
                ready[idx] = (src, dst, *fut.result())
            except Exception as e:
                report(src, e, ok=False)
        if not ready:
            return 1

        # One model run for the whole batch: loading the model costs seconds, each image far less.
        # As each "<in> -> <out> done" line arrives, resizing and saving start on the CPU pool.
        proc = subprocess.Popen(
            [BIN, "-i", feed_dir, "-o", out_dir, "-n", MODELS[a.model], "-s", "4", "-f", "png",
             "-m", HERE / "vendor/re/models", "-v"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        tail, finishing = [], []

        def submit_finish(idx):
            src, dst, size, icc = ready.pop(idx)
            fut = pool.submit(finish, out_dir / f"{idx:05d}.png", dst, size, a.scale, a.max_size, a.quality, icc)
            fut.add_done_callback(lambda f: report(src, f"{src} -> {dst} ({f.result()[0]}x{f.result()[1]})")
                                  if not f.exception() else report(src, f.exception(), ok=False))
            finishing.append(fut)

        for line in proc.stderr:
            line = line.strip()
            if line.endswith(" done"):
                idx = int(Path(line.split(" -> ")[-1].removesuffix(" done")).stem)
                if idx in ready:
                    submit_finish(idx)
            elif line and not line.startswith("[") and not line.endswith("%"):
                tail.append(line)  # keep real messages, not GPU info or percentages
        proc.wait()
        for idx in list(ready):  # outputs the binary wrote without a "done" line
            if (out_dir / f"{idx:05d}.png").exists():
                submit_finish(idx)
        for idx, (src, *_rest) in list(ready.items()):
            report(src, tail[-1] if tail else "upscaler failed", ok=False)
        for fut in finishing:
            fut.exception()  # wait for every save before the temp folder is removed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
