#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24"]
# ///
"""PDF toolkit: merge, split, compress, convert, edit pages, extract, OCR.

Run `pdftool <command> -h` for details on each command.
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
OFFICE_EXTS = {".pptx", ".ppt", ".odp", ".key", ".docx", ".doc", ".odt", ".rtf",
               ".xlsx", ".xls", ".ods", ".txt"}
OVERWRITE = False


def unique(path):
    """Return path, or 'name (2).ext' etc. if it already exists."""
    path = Path(path)
    n = 2
    while path.exists():
        path = path.with_name(f"{path.stem.rsplit(' (', 1)[0]} ({n}){path.suffix}")
        n += 1
    return path


def out_path(src, suffix, ext, explicit=None):
    """Explicit outputs need -y to replace; default outputs get a free name."""
    if explicit:
        explicit = Path(explicit)
        if explicit.exists() and not OVERWRITE:
            raise SystemExit(f"error: {explicit} exists (use -y to replace)")
        return explicit
    return unique(Path(src).with_name(f"{Path(src).stem}{suffix}{ext}"))


def parse_pages(spec, n):
    """'1-3,5,8-' (1-based, open ends allowed) -> list of 0-based indexes, in the given order."""
    out = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        lo, sep, hi = part.partition("-")
        a = int(lo) if lo else 1
        b = (int(hi) if hi else n) if sep else a
        if not (1 <= a <= n and 1 <= b <= n):
            raise SystemExit(f"error: page range '{part}' outside 1-{n}")
        out.extend(range(a - 1, b) if a <= b else range(a - 1, b - 2, -1))
    if not out:
        raise SystemExit("error: empty page list")
    return out


def open_as_pdf(path, tmp):
    """Open a PDF, image, or office document as a PyMuPDF PDF document."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".pdf":
        return pymupdf.open(path)
    if ext in IMAGE_EXTS:
        # shortcut: EXIF rotation in photos is ignored; run imgconvert first if a phone photo comes out sideways.
        with pymupdf.open(path) as img:
            return pymupdf.open("pdf", img.convert_to_pdf())
    if ext in OFFICE_EXTS:
        # A private LibreOffice profile avoids clashing with a LibreOffice window that is already open.
        r = subprocess.run(
            ["soffice", f"-env:UserInstallation=file://{tmp}/lo-profile", "--headless",
             "--convert-to", "pdf", "--outdir", tmp, str(path)],
            capture_output=True, text=True)
        pdf = Path(tmp) / f"{path.stem}.pdf"
        if not pdf.exists():
            raise SystemExit(f"error: LibreOffice could not convert {path}: {r.stderr.strip() or r.stdout.strip()}")
        return pymupdf.open(pdf)
    raise SystemExit(f"error: unsupported file type: {path}")


def save(doc, dst):
    doc.save(dst, garbage=3, deflate=True)
    print(f"{dst} ({doc.page_count} pages)")


# ---- commands -------------------------------------------------------------

def cmd_merge(a):
    files = sorted(a.inputs, key=lambda p: str(p).lower()) if a.sort else a.inputs
    dst = out_path(files[0], "", ".pdf", a.output) if a.output else unique(Path(files[0]).with_name("merged.pdf"))
    with tempfile.TemporaryDirectory() as tmp, pymupdf.open() as out:
        for f in files:
            with open_as_pdf(f, tmp) as d:
                out.insert_pdf(d)
        save(out, dst)


def cmd_split(a):
    with pymupdf.open(a.input) as doc:
        n = doc.page_count
        if a.each:
            starts = list(range(n))
        else:
            starts = sorted({0, *parse_pages(a.at, n)})
        for i, start in enumerate(starts):
            end = starts[i + 1] - 1 if i + 1 < len(starts) else n - 1
            with pymupdf.open() as part:
                part.insert_pdf(doc, from_page=start, to_page=end)
                save(part, out_path(a.input, f"_p{start + 1}-{end + 1}" if end > start else f"_p{start + 1}", ".pdf"))


def cmd_pages(a):
    with pymupdf.open(a.input) as doc:
        doc.select(parse_pages(a.pages, doc.page_count))
        save(doc, out_path(a.input, "_pages", ".pdf", a.output))


def cmd_delete(a):
    with pymupdf.open(a.input) as doc:
        drop = set(parse_pages(a.pages, doc.page_count))
        if len(drop) == doc.page_count:
            raise SystemExit("error: that would delete every page")
        doc.select([i for i in range(doc.page_count) if i not in drop])
        save(doc, out_path(a.input, "_trimmed", ".pdf", a.output))


def cmd_rotate(a):
    if a.degrees % 90:
        raise SystemExit("error: degrees must be a multiple of 90")
    with pymupdf.open(a.input) as doc:
        for i in parse_pages(a.pages or "1-", doc.page_count):
            page = doc[i]
            page.set_rotation((page.rotation + a.degrees) % 360)
        save(doc, out_path(a.input, "_rotated", ".pdf", a.output))


def cmd_compress(a):
    for src in a.inputs:
        dst = out_path(src, "_compressed", ".pdf", a.output if len(a.inputs) == 1 else None)
        r = subprocess.run(
            ["gs", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5", f"-dPDFSETTINGS=/{a.level}",
             "-dNOPAUSE", "-dBATCH", "-dQUIET", f"-sOutputFile={dst}", str(src)],
            capture_output=True, text=True)
        if r.returncode != 0 or not dst.exists():
            raise SystemExit(f"error: ghostscript failed on {src}: {r.stderr.strip()}")
        before, after = Path(src).stat().st_size, dst.stat().st_size
        if after >= before:
            dst.unlink()
            print(f"{src}: already as small as it gets ({before / 1e6:.2f} MB), no file written")
        else:
            print(f"{dst} ({before / 1e6:.2f} MB -> {after / 1e6:.2f} MB, -{100 - after * 100 // before}%)")


def cmd_topdf(a):
    with tempfile.TemporaryDirectory() as tmp:
        for src in a.inputs:
            if Path(src).suffix.lower() == ".pdf":
                print(f"skip {src}: already a PDF", file=sys.stderr)
                continue
            with open_as_pdf(src, tmp) as doc:
                save(doc, out_path(src, "", ".pdf", a.output if len(a.inputs) == 1 else None))


def cmd_toimages(a):
    for src in a.inputs:
        with pymupdf.open(src) as doc:
            folder = unique(Path(src).with_name(f"{Path(src).stem}_pages"))
            folder.mkdir()
            idx = parse_pages(a.pages, doc.page_count) if a.pages else range(doc.page_count)
            for i in idx:
                doc[i].get_pixmap(dpi=a.dpi).save(folder / f"page-{i + 1:03d}.{a.format}")
            print(f"{folder}/ ({len(idx)} images at {a.dpi} dpi)")


def cmd_text(a):
    for src in a.inputs:
        with pymupdf.open(src) as doc:
            text = "\f".join(page.get_text() for page in doc)  # form feed between pages
        dst = out_path(src, "", ".txt")
        dst.write_text(text)
        print(f"{dst} ({len(text)} chars)" + ("  -- no text found; try `pdftool ocr` first" if not text.strip() else ""))


def cmd_images(a):
    for src in a.inputs:
        with pymupdf.open(src) as doc:
            folder = unique(Path(src).with_name(f"{Path(src).stem}_images"))
            seen, count = set(), 0
            for page in doc:
                for img in page.get_images(full=True):
                    xref = img[0]
                    if xref in seen:
                        continue
                    seen.add(xref)
                    # shortcut: transparency masks are saved as-is, not merged into the image; fine for photos/figures.
                    data = doc.extract_image(xref)
                    if not data:
                        continue
                    folder.mkdir(exist_ok=True)
                    count += 1
                    (folder / f"image-{count:03d}.{data['ext']}").write_bytes(data["image"])
            print(f"{folder}/ ({count} images)" if count else f"{src}: no embedded images")


def cmd_ocr(a):
    if not shutil.which("ocrmypdf"):
        raise SystemExit("error: ocrmypdf not installed. Run: sudo apt install ocrmypdf")
    for src in a.inputs:
        dst = out_path(src, "_ocr", ".pdf", a.output if len(a.inputs) == 1 else None)
        r = subprocess.run(["ocrmypdf", "--skip-text", "-l", a.lang, str(src), str(dst)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"error: ocrmypdf failed on {src}: {r.stderr.strip().splitlines()[-1]}")
        print(f"{dst} (searchable)")


def main(argv=None):
    global OVERWRITE
    ap = argparse.ArgumentParser(prog="pdftool", description=__doc__.splitlines()[0])
    sub =ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, fn, help, many=False, output=True):
        p = sub.add_parser(name, help=help, description=help)
        if many:
            p.add_argument("inputs", nargs="+", type=Path)
        else:
            p.add_argument("input", type=Path)
        if output:
            p.add_argument("-o", "--output", type=Path, help="output file (default: next to input)")
            p.add_argument("-y", "--overwrite", action="store_true", help="allow -o to replace an existing file")
        p.set_defaults(fn=fn, overwrite=False)
        return p

    p = add("merge", cmd_merge, "combine PDFs, images and office files into one PDF", many=True)
    p.add_argument("--sort", action="store_true", help="order inputs by filename instead of as given")
    p = add("split", cmd_split, "split into parts", output=False)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--at", help="start a new part at these pages, e.g. 4,10")
    g.add_argument("--each", action="store_true", help="one file per page")
    p = add("pages", cmd_pages, "keep only these pages, in this order (extract / reorder)")
    p.add_argument("pages", help="e.g. 3-5,1 or 10-1 for reversed")
    p = add("delete", cmd_delete, "remove pages")
    p.add_argument("pages", help="e.g. 2,4-6")
    p = add("rotate", cmd_rotate, "rotate pages clockwise")
    p.add_argument("degrees", type=int, help="90, 180 or 270 (negative for counter-clockwise)")
    p.add_argument("-p", "--pages", help="pages to rotate (default: all)")
    p = add("compress", cmd_compress, "shrink file size with Ghostscript", many=True)
    p.add_argument("--level", choices=["screen", "ebook", "printer"], default="ebook",
                   help="screen=72dpi smallest, ebook=150dpi (default), printer=300dpi")
    add("topdf", cmd_topdf, "convert slides, docs or images to PDF (one PDF each)", many=True)
    p = add("toimages", cmd_toimages, "render pages to images, into <name>_pages/", many=True, output=False)
    p.add_argument("--dpi", type=int, default=150)
    p.add_argument("-f", "--format", choices=["png", "jpg"], default="png")
    p.add_argument("-p", "--pages", help="only these pages, e.g. 1-3")
    add("text", cmd_text, "extract all text to <name>.txt", many=True, output=False)
    add("images", cmd_images, "extract embedded images into <name>_images/", many=True, output=False)
    p = add("ocr", cmd_ocr, "make scanned PDFs searchable (needs ocrmypdf)", many=True)
    p.add_argument("-l", "--lang", default="eng", help="tesseract language code(s), e.g. eng+spa")

    a = ap.parse_args(argv)
    OVERWRITE = a.overwrite
    inputs = a.inputs if hasattr(a, "inputs") else [a.input]
    for f in inputs:
        if not f.is_file():
            raise SystemExit(f"error: {f} not found")
    a.fn(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
