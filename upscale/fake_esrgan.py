#!/usr/bin/env python3
# Folder in, folder out, '<in> -> <out> done' on stderr, like realesrgan-ncnn-vulkan -v.
import sys
from pathlib import Path
from PIL import Image
a = sys.argv
src, dst = Path(a[a.index("-i") + 1]), Path(a[a.index("-o") + 1])
for f in sorted(p for p in src.iterdir() if not p.is_symlink()):
    im = Image.open(f)  # like the real binary: decodes pixels, ignores EXIF orientation
    out = dst / (f.stem + ".png")
    im.resize((im.width * 4, im.height * 4)).save(out)
    print(f"{f} -> {out} done", file=sys.stderr, flush=True)
