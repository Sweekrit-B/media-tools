#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["rembg>=2.0.60", "onnxruntime>=1.18", "pillow>=11.2"]
# ///
"""Remove image backgrounds locally with rembg. The model (about 170 MB) downloads on first use.

Usage:
  cutout photo.jpg                 -> photo_cutout.png (transparent background)
  cutout drawing.png -m anime
  cutout portrait.jpg --bg white   -> photo_cutout.png on white
"""
import argparse
import sys
from pathlib import Path

from PIL import Image, ImageColor, ImageOps

MODELS = {"general": "isnet-general-use", "person": "u2net_human_seg", "anime": "isnet-anime"}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cutout", description="Remove image backgrounds.")
    ap.add_argument("inputs", nargs="+", type=Path, help="image files")
    ap.add_argument("-m", "--model", choices=MODELS, default="general",
                    help="general (default), person (portraits), anime (drawings)")
    ap.add_argument("--bg", help="fill the background with a colour instead of transparency, e.g. white or #1e90ff")
    ap.add_argument("-o", "--output", type=Path, help="output folder (default: next to input)")
    ap.add_argument("-y", "--overwrite", action="store_true", help="replace existing output files")
    a = ap.parse_args(argv)
    if a.bg:
        try:
            bg = ImageColor.getrgb(a.bg)
        except ValueError:
            ap.error(f"unknown colour {a.bg!r}; use a name like white or a hex code like #1e90ff")

    from rembg import new_session, remove  # slow import; after argument checks so --help stays fast

    # One session for the whole batch: the model loads once and ONNX Runtime already uses every core per image.
    session = new_session(MODELS[a.model])
    n, failed = len(a.inputs), 0
    for k, src in enumerate(a.inputs, 1):
        dst = (a.output or src.parent) / f"{src.stem}_cutout.png"
        try:
            if not src.is_file():
                raise RuntimeError("not found")
            if dst.exists() and not a.overwrite:
                raise RuntimeError(f"{dst} exists (use -y to replace)")
            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                out = remove(im, session=session)
            if a.bg:
                flat = Image.new("RGB", out.size, bg)
                flat.paste(out, mask=out.getchannel("A"))
                out = flat
            dst.parent.mkdir(parents=True, exist_ok=True)
            out.save(dst)
            kept = sum(out.getchannel("A").histogram()[128:]) / (out.width * out.height) if not a.bg else None
            note = f", {kept:.0%} kept" if kept is not None else f", on {a.bg}"
            if kept is not None and kept < 0.01:
                note += " -- nothing found; try -m person or -m anime"
            print(f"[{k}/{n}] {src} -> {dst} ({out.width}x{out.height}{note})", flush=True)
        except Exception as e:
            print(f"[{k}/{n}] FAIL {src}: {e}", file=sys.stderr, flush=True)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
