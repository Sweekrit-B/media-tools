#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24"]
# ///
"""PDF toolkit: merge, split, compress, convert, edit pages, extract, OCR.

Run `pdftool <command> -h` for details on each command.
"""
import argparse
import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path

import pymupdf

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
OFFICE_EXTS = {".pptx", ".ppt", ".odp", ".key", ".docx", ".doc", ".odt", ".rtf",
               ".xlsx", ".xls", ".ods", ".txt"}


def unique(path):
    """Return path, or 'name (2).ext' etc. if it already exists."""
    path = Path(path)
    n = 2
    while path.exists():
        path = path.with_name(f"{path.stem.rsplit(' (', 1)[0]} ({n}){path.suffix}")
        n += 1
    return path


def out_path(src, suffix, ext, explicit=None, overwrite=False):
    """Explicit outputs need -y to replace; default outputs get a free name."""
    if explicit:
        explicit = Path(explicit)
        if explicit.resolve() == Path(src).resolve():
            raise SystemExit(f"error: output {explicit} is the input file; pick another name")
        if explicit.exists() and not overwrite:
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
        try:
            a = int(lo) if lo else 1
            b = (int(hi) if hi else n) if sep else a
        except ValueError:
            raise SystemExit(f"error: '{part}' is not a page or range like 1-3,5") from None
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
    return f"{dst} ({doc.page_count} pages)"


def each(fn, a):
    """Run fn(src, a) for every input, in parallel, printing [done/total] as each finishes."""
    n, failed = len(a.inputs), 0
    # One input: stay in-process. Several: one process per CPU core (PyMuPDF work holds the GIL).
    pool = ProcessPoolExecutor if n > 1 else ThreadPoolExecutor
    with pool(max_workers=min(n, os.cpu_count() or 1)) as ex:
        futures = {ex.submit(fn, src, a): src for src in a.inputs}
        for k, fut in enumerate(as_completed(futures), 1):
            try:
                print(f"[{k}/{n}] {fut.result()}", flush=True)
            except (Exception, SystemExit) as e:
                print(f"[{k}/{n}] FAIL {futures[fut]}: {str(e).removeprefix('error: ')}", file=sys.stderr, flush=True)
                failed += 1
    return 1 if failed else 0


def explicit_out(a):
    """-o applies only when there is a single input."""
    return a.output if len(a.inputs) == 1 else None


# ---- whole-batch commands ---------------------------------------------------

def cmd_merge(a):
    files = sorted(a.inputs, key=lambda p: str(p).lower()) if a.sort else a.inputs
    dst = out_path(files[0], "", ".pdf", a.output, a.overwrite) if a.output \
        else unique(Path(files[0]).with_name("merged.pdf"))
    with tempfile.TemporaryDirectory() as tmp, pymupdf.open() as out:
        for k, f in enumerate(files, 1):
            with open_as_pdf(f, tmp) as d:
                out.insert_pdf(d)
            print(f"[{k}/{len(files)}] added {f}", flush=True)
        print(save(out, dst))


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
                print(save(part, out_path(a.input, f"_p{start + 1}-{end + 1}" if end > start else f"_p{start + 1}", ".pdf")))


def cmd_pages(a):
    with pymupdf.open(a.input) as doc:
        doc.select(parse_pages(a.pages, doc.page_count))
        print(save(doc, out_path(a.input, "_pages", ".pdf", a.output, a.overwrite)))


def cmd_delete(a):
    with pymupdf.open(a.input) as doc:
        drop = set(parse_pages(a.pages, doc.page_count))
        if len(drop) == doc.page_count:
            raise SystemExit("error: that would delete every page")
        doc.select([i for i in range(doc.page_count) if i not in drop])
        print(save(doc, out_path(a.input, "_trimmed", ".pdf", a.output, a.overwrite)))


def cmd_rotate(a):
    if a.degrees % 90:
        raise SystemExit("error: degrees must be a multiple of 90")
    with pymupdf.open(a.input) as doc:
        for i in parse_pages(a.pages or "1-", doc.page_count):
            page = doc[i]
            page.set_rotation((page.rotation + a.degrees) % 360)
        print(save(doc, out_path(a.input, "_rotated", ".pdf", a.output, a.overwrite)))


# ---- per-file commands (run through each(), return a one-line result) ------

def one_compress(src, a):
    dst = out_path(src, "_compressed", ".pdf", explicit_out(a), a.overwrite)
    r = subprocess.run(
        ["gs", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5", f"-dPDFSETTINGS=/{a.level}",
         "-dNOPAUSE", "-dBATCH", "-dQUIET", f"-sOutputFile={dst}", str(src)],
        capture_output=True, text=True)
    if r.returncode != 0 or not dst.exists():
        raise SystemExit(f"error: ghostscript failed on {src}: {r.stderr.strip()}")
    before, after = Path(src).stat().st_size, dst.stat().st_size
    if after >= before:
        dst.unlink()
        return f"{src}: already as small as it gets ({before / 1e6:.2f} MB), no file written"
    return f"{dst} ({before / 1e6:.2f} MB -> {after / 1e6:.2f} MB, -{100 - after * 100 // before}%)"


def one_topdf(src, a):
    if Path(src).suffix.lower() == ".pdf":
        return f"skip {src}: already a PDF"
    with tempfile.TemporaryDirectory() as tmp, open_as_pdf(src, tmp) as doc:  # own LibreOffice profile per file
        return save(doc, out_path(src, "", ".pdf", explicit_out(a), a.overwrite))


def one_toimages(src, a):
    with pymupdf.open(src) as doc:
        idx = parse_pages(a.pages, doc.page_count) if a.pages else range(doc.page_count)
        folder = unique(Path(src).with_name(f"{Path(src).stem}_pages"))
        folder.mkdir()
        for i in idx:
            doc[i].get_pixmap(dpi=a.dpi).save(folder / f"page-{i + 1:03d}.{a.format}")
    return f"{folder}/ ({len(idx)} images at {a.dpi} dpi)"


def one_text(src, a):
    with pymupdf.open(src) as doc:
        text = "\f".join(page.get_text() for page in doc)  # form feed between pages
    dst = out_path(src, "", ".txt")
    dst.write_text(text)
    return f"{dst} ({len(text)} chars)" + ("  -- no text found; try `pdftool ocr` first" if not text.strip() else "")


def one_images(src, a):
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
    return f"{folder}/ ({count} images)" if count else f"{src}: no embedded images"


def one_ocr(src, a):
    if not shutil.which("ocrmypdf"):
        raise SystemExit("error: ocrmypdf not installed. Run: sudo apt install ocrmypdf")
    dst = out_path(src, "_ocr", ".pdf", explicit_out(a), a.overwrite)
    cores = str(max(1, (os.cpu_count() or 1) // len(a.inputs)))  # split cores between files running at once
    r = subprocess.run(["ocrmypdf", "--skip-text", "--jobs", cores, "-l", a.lang, str(src), str(dst)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"error: ocrmypdf failed on {src}: {(r.stderr.strip().splitlines() or ['unknown error'])[-1]}")
    return f"{dst} (searchable)"


def one_number(src, a):
    with pymupdf.open(src) as doc:
        total = doc.page_count
        for i, page in enumerate(doc):
            label = a.label.format(n=i + a.start, total=total + a.start - 1)
            r = page.rect
            width = pymupdf.get_text_length(label, fontsize=10)
            x = r.width - 36 - width if a.pos == "bottom-right" else (r.width - width) / 2
            # insert_text works in unrotated page space; derotate so numbers sit at the visible bottom.
            page.insert_text(pymupdf.Point(x, r.height - 24) * page.derotation_matrix, label, fontsize=10,
                             rotate=page.rotation, color=(0.25, 0.25, 0.25))
        return save(doc, out_path(src, "_numbered", ".pdf", explicit_out(a), a.overwrite))


def one_watermark(src, a):
    with pymupdf.open(src) as doc:
        for page in doc:
            r = page.rect
            size = min(r.width, r.height) / max(6, len(a.text)) * 1.6
            width = pymupdf.get_text_length(a.text, fontsize=size)
            centre = pymupdf.Point(r.width / 2, r.height / 2)
            start = pymupdf.Point(centre.x - width / 2, centre.y + size / 3)
            page.insert_text(start * page.derotation_matrix, a.text, fontsize=size, color=(0.5, 0.5, 0.5),
                             fill_opacity=a.opacity, stroke_opacity=a.opacity,
                             morph=(centre * page.derotation_matrix, pymupdf.Matrix(45)))
        return save(doc, out_path(src, "_watermarked", ".pdf", explicit_out(a), a.overwrite))


def password(a):
    # shortcut: --password is visible to other local users in `ps`; fine on a personal machine, prompt otherwise.
    return a.password if a.password is not None else getpass.getpass("PDF password: ")


def one_lock(src, a):
    pw = a.password
    if not pw:
        raise SystemExit("error: empty password")
    with pymupdf.open(src) as doc:
        if doc.needs_pass:
            raise SystemExit(f"error: {src} is already locked")
        dst = out_path(src, "_locked", ".pdf", explicit_out(a), a.overwrite)
        doc.save(dst, garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw=pw, user_pw=pw)
        return f"{dst} ({doc.page_count} pages, AES-256)"


def one_unlock(src, a):
    with pymupdf.open(src) as doc:
        if not doc.needs_pass:
            raise SystemExit(f"error: {src} has no password")
        if not doc.authenticate(a.password):
            raise SystemExit(f"error: wrong password for {src}")
        dst = out_path(src, "_unlocked", ".pdf", explicit_out(a), a.overwrite)
        doc.save(dst, garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_NONE)
        return f"{dst} ({doc.page_count} pages, no password)"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pdftool", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, fn, help, many=False, output=True, per_file=False):
        p = sub.add_parser(name, help=help, description=help)
        if many:
            p.add_argument("inputs", nargs="+", type=Path)
        else:
            p.add_argument("input", type=Path)
        if output:
            p.add_argument("-o", "--output", type=Path, help="output file (default: next to input)")
            p.add_argument("-y", "--overwrite", action="store_true", help="allow -o to replace an existing file")
        p.set_defaults(fn=fn, overwrite=False, output=None, per_file=per_file)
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
    p = add("compress", one_compress, "shrink file size with Ghostscript", many=True, per_file=True)
    p.add_argument("--level", choices=["screen", "ebook", "printer"], default="ebook",
                   help="screen=72dpi smallest, ebook=150dpi (default), printer=300dpi")
    add("topdf", one_topdf, "convert slides, docs or images to PDF (one PDF each)", many=True, per_file=True)
    p = add("toimages", one_toimages, "render pages to images, into <name>_pages/", many=True, output=False, per_file=True)
    p.add_argument("--dpi", type=int, default=150)
    p.add_argument("-f", "--format", choices=["png", "jpg"], default="png")
    p.add_argument("-p", "--pages", help="only these pages, e.g. 1-3")
    add("text", one_text, "extract all text to <name>.txt", many=True, output=False, per_file=True)
    add("images", one_images, "extract embedded images into <name>_images/", many=True, output=False, per_file=True)
    p = add("ocr", one_ocr, "make scanned PDFs searchable (needs ocrmypdf)", many=True, per_file=True)
    p.add_argument("-l", "--lang", default="eng", help="tesseract language code(s), e.g. eng+spa")
    p = add("number", one_number, "add page numbers", many=True, per_file=True)
    p.add_argument("--start", type=int, default=1, help="number on the first page (default 1)")
    p.add_argument("--pos", choices=["bottom-center", "bottom-right"], default="bottom-center")
    p.add_argument("--label", default="{n}", help='text per page, e.g. "Page {n} of {total}" (default "{n}")')
    p = add("watermark", one_watermark, "stamp diagonal text across every page", many=True, per_file=True)
    p.add_argument("text", help='e.g. "DRAFT" or "CONFIDENTIAL"')
    p.add_argument("--opacity", type=float, default=0.15, help="0.05 faint to 1 solid (default 0.15)")
    for name, fn, help in [("lock", one_lock, "add a password (AES-256)"), ("unlock", one_unlock, "remove a password you know")]:
        p = add(name, fn, help, many=True, per_file=True)
        p.add_argument("--password", help="password (asked for if left out)")

    a = ap.parse_args(argv)
    inputs = a.inputs if hasattr(a, "inputs") else [a.input]
    for f in inputs:
        if not f.is_file():
            raise SystemExit(f"error: {f} not found")
    if a.cmd in ("lock", "unlock"):
        a.password = password(a)  # ask once here, not in each worker
    # Only the two placeholders: str.format would otherwise allow lookups like {n.__class__}.
    if a.cmd == "number" and not re.fullmatch(r"(?:[^{}]|\{n\}|\{total\})*", a.label):
        raise SystemExit("error: --label may only use {n} and {total}")
    if a.cmd == "watermark" and not 0 < a.opacity <= 1:
        raise SystemExit("error: --opacity must be between 0 and 1")
    if a.per_file:
        return each(a.fn, a)
    a.fn(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
