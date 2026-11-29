#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow>=11.2", "pillow-heif>=0.18"]
# ///
"""Convert images between HEIC, JPG, PNG, WebP, AVIF, TIFF, BMP and GIF.

Usage:
  imgconvert IMG_1234.HEIC -f jpg            -> IMG_1234.jpg
  imgconvert ~/Pictures/iphone -f jpg -o out/ -> every image in folder, into out/
  imgconvert logo.png -f webp -q 80
"""
import argparse
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

FORMATS = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "heic": "HEIF",
           "avif": "AVIF", "tiff": "TIFF", "bmp": "BMP", "gif": "GIF"}
NO_ALPHA = {"jpg", "bmp"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".avif",
              ".tif", ".tiff", ".bmp", ".gif"}


def collect(paths):
    for p in map(Path, paths):
        if p.is_dir():
            yield from sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTS)
        elif p.is_file():
            yield p
        else:
            print(f"skip: {p} not found", file=sys.stderr)


def convert_one(src, dst, fmt, quality, strip=False):
    # shortcut: multi-frame inputs (animated GIF, HEIC bursts) keep only the first frame.
    with Image.open(src) as im:
        icc = im.info.get("icc_profile")
        exif = im.getexif()
        im = ImageOps.exif_transpose(im)  # bake in rotation so viewers that ignore EXIF still show it upright
        exif.pop(0x0112, None)  # orientation tag is now applied
        if strip:
            exif = Image.Exif()  # drops GPS, camera, dates; the colour profile is not personal and stays
            for key in ("exif", "xmp", "XML:com.adobe.xmp"):  # some encoders copy these from im.info
                im.info.pop(key, None)
        if fmt in NO_ALPHA and im.mode in ("RGBA", "LA", "PA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, "white")
            bg.paste(im, mask=im.getchannel("A"))
            im = bg
        elif fmt in NO_ALPHA and im.mode != "RGB":
            im = im.convert("RGB")
        elif im.mode not in ("RGB", "RGBA", "L", "LA", "P", "I;16"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        kwargs = {"quality": quality} if fmt in {"jpg", "webp", "heic", "avif"} else {}
        if icc:
            kwargs["icc_profile"] = icc
        if exif and fmt != "gif":
            kwargs["exif"] = exif.tobytes()
        elif strip and fmt != "gif":
            kwargs["exif"] = None if fmt == "heic" else b""  # pillow-heif rejects b"", Pillow encoders want bytes
        dst.parent.mkdir(parents=True, exist_ok=True)
        im.save(dst, FORMATS[fmt], **kwargs)
        return im.size


def main(argv=None):
    ap = argparse.ArgumentParser(description="Convert images between formats.")
    ap.add_argument("inputs", nargs="+", help="image files and/or folders")
    ap.add_argument("-f", "--format", required=True, choices=FORMATS, help="output format")
    ap.add_argument("-o", "--output", type=Path,
                    help="output file (single input) or folder (default: next to input)")
    ap.add_argument("-q", "--quality", type=int, default=92, help="jpg/webp/heic/avif quality (default 92)")
    ap.add_argument("-y", "--overwrite", action="store_true", help="replace existing output files")
    ap.add_argument("--strip", action="store_true", help="remove EXIF/XMP metadata (GPS location, camera, dates)")
    a = ap.parse_args(argv)

    files = list(collect(a.inputs))
    if not files:
        sys.exit("error: no images found")
    single_file_out = a.output and len(files) == 1 and a.output.suffix

    failed, jobs, claimed = 0, {}, set()
    with ProcessPoolExecutor(max_workers=min(len(files), os.cpu_count() or 1)) as pool:
        for src in files:
            dst = a.output if single_file_out else (a.output or src.parent) / f"{src.stem}.{a.format}"
            if dst.resolve() == src.resolve():
                print(f"skip {src}: already {a.format}", file=sys.stderr)
                continue
            # claimed: a.png and a.jpg in one batch would both write a.webp
            if dst.resolve() in claimed or (dst.exists() and not a.overwrite):
                print(f"skip {src}: {dst} exists (use -y to replace)", file=sys.stderr)
                failed += 1
                continue
            claimed.add(dst.resolve())
            jobs[pool.submit(convert_one, src, dst, a.format, a.quality, a.strip)] = (src, dst)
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
