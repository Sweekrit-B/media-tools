#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24"]
# ///
"""End-to-end checks for pdftool. Run: ./test_pdftool.py"""
import shutil
import tempfile
from pathlib import Path

import pymupdf

import pdftool as pt


def make_pdf(path, n, image=False):
    doc = pymupdf.open()
    for i in range(1, n + 1):
        page = doc.new_page()
        page.insert_text((72, 72), f"Page {i}", fontsize=24)
        if image:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 400), 0)
            pix.set_rect(pix.irect, (200, 40, 40))
            page.insert_image(pymupdf.Rect(72, 100, 472, 500), pixmap=pix)
    doc.save(path)


def texts(path):
    with pymupdf.open(path) as d:
        return [p.get_text().strip() for p in d]


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    a, b = d / "a.pdf", d / "b.pdf"
    make_pdf(a, 5)
    make_pdf(b, 2, image=True)
    png = d / "pic.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 80), 0).save(png)

    # merge: PDFs + image, in the order given
    pt.main(["merge", str(b), str(a), str(png)])
    assert texts(d / "merged.pdf")[:3] == ["Page 1", "Page 2", "Page 1"]
    assert len(texts(d / "merged.pdf")) == 8
    pt.main(["merge", str(a), str(b)])  # second merge gets a free name, original untouched
    assert (d / "merged (2).pdf").exists()

    # split at pages 3 and 5 -> 1-2, 3-4, 5
    pt.main(["split", str(a), "--at", "3,5"])
    assert texts(d / "a_p1-2.pdf") == ["Page 1", "Page 2"]
    assert texts(d / "a_p3-4.pdf") == ["Page 3", "Page 4"]
    assert texts(d / "a_p5.pdf") == ["Page 5"]

    # pages: extract + reorder, delete, rotate
    pt.main(["pages", str(a), "4-5,1"])
    assert texts(d / "a_pages.pdf") == ["Page 4", "Page 5", "Page 1"]
    pt.main(["delete", str(a), "2-4"])
    assert texts(d / "a_trimmed.pdf") == ["Page 1", "Page 5"]
    pt.main(["rotate", str(a), "90", "-p", "2"])
    with pymupdf.open(d / "a_rotated.pdf") as r:
        assert [p.rotation for p in r] == [0, 90, 0, 0, 0]

    # bad page specs are rejected
    for bad in (["pages", str(a), "0-2"], ["pages", str(a), "6"], ["delete", str(a), "1-5"]):
        try:
            pt.main(bad)
            raise AssertionError(f"accepted {bad}")
        except SystemExit:
            pass

    # explicit -o refuses to overwrite without -y
    try:
        pt.main(["pages", str(a), "1", "-o", str(b)])
        raise AssertionError("overwrote without -y")
    except SystemExit:
        pass

    # toimages, text, images
    pt.main(["toimages", str(a), "-p", "1-2", "--dpi", "50"])
    assert sorted(p.name for p in (d / "a_pages").iterdir()) == ["page-001.png", "page-002.png"]
    pt.main(["text", str(a)])
    assert (d / "a.txt").read_text().count("Page") == 5
    pt.main(["images", str(b)])
    assert len(list((d / "b_images").iterdir())) == 1  # same image on 2 pages, saved once

    # Batch in parallel: one corrupt file fails, the others still finish.
    bad = d / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    assert pt.main(["text", str(a), str(b), str(bad)]) == 1
    assert (d / "a (2).txt").exists() and (d / "b.txt").exists() and not (d / "bad.txt").exists()

    # compress (ghostscript) and office -> PDF (LibreOffice)
    pt.main(["compress", str(b)])
    if shutil.which("soffice"):
        txt = d / "notes.txt"
        txt.write_text("hello from libreoffice")
        pt.main(["topdf", str(txt), "-o", str(d / "notes.pdf"), "-y"])
        assert "hello from libreoffice" in texts(d / "notes.pdf")[0]

    # page numbers, watermark, password lock / unlock
    pt.main(["number", str(a), "--label", "Page {n} of {total}"])
    assert texts(d / "a_numbered.pdf")[2].endswith("Page 3 of 5")
    try:
        pt.main(["number", str(a), "--label", "{x}"])
        raise AssertionError("accepted a bad label")
    except SystemExit:
        pass
    pt.main(["watermark", str(a), "DRAFT"])
    assert all("DRAFT" in t for t in texts(d / "a_watermarked.pdf"))
    pt.main(["lock", str(a), "--password", "hunter2"])
    with pymupdf.open(d / "a_locked.pdf") as locked:
        assert locked.needs_pass and not locked.authenticate("wrong") and locked.authenticate("hunter2")
    assert pt.main(["unlock", str(d / "a_locked.pdf"), "--password", "wrong"]) == 1
    assert not (d / "a_locked_unlocked.pdf").exists()
    pt.main(["unlock", str(d / "a_locked.pdf"), "--password", "hunter2"])
    with pymupdf.open(d / "a_locked_unlocked.pdf") as opened:
        assert not opened.needs_pass and opened.page_count == 5

print("all pdftool tests passed")
