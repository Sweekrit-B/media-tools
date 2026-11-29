# media-tools

Local image and PDF tools for Linux, usable three ways: a desktop app, command-line tools, and right-click actions in GNOME Files (Nautilus). Everything runs on your machine; no files are uploaded anywhere.

| Tool | Command | What it does |
|---|---|---|
| Upscale | `upscale` | AI upscaling with [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) on any Vulkan GPU, 2x to 4x, photo or art/anime model |
| Convert | `imgconvert` | Convert between HEIC, JPG, PNG, WebP, AVIF, TIFF, BMP, and GIF, keeping rotation, colour profile, and EXIF |
| PDF | `pdftool` | Merge, split, compress, rotate, extract or delete pages, convert slides/docs/images to PDF, render pages to images, extract text and images, OCR |
| App | `media-tools` | A desktop window for all of the above, with drag and drop |

## Install

Requirements: Linux with GNOME (other desktops work for the commands), Python 3 with Pillow (`python3-pil`), [uv](https://docs.astral.sh/uv/), Ghostscript, and LibreOffice for slide and document conversion. The desktop app uses WebKitGTK (`gir1.2-webkit2-4.1`) and falls back to Chrome or Chromium in app mode.

```bash
git clone https://github.com/Sweekrit-B/media-tools.git
cd media-tools
./install.sh
```

The installer:

1. Downloads the Real-ESRGAN ncnn-vulkan binary and models (about 45 MB) into `upscale/vendor/`.
2. Links `upscale`, `imgconvert`, `pdftool`, and `media-tools` into `~/.local/bin`.
3. Adds **Media Tools** to the app menu.
4. Adds right-click entries under **Scripts → Images** and **Scripts → PDF** in Files. Restart Files with `nautilus -q` if they do not appear.

For OCR, also run `sudo apt install ocrmypdf`.

## Desktop app

Open **Media Tools** from the app menu, or run `media-tools`. Drop files onto the window, pick a tool and its options, and press the run button. A progress bar shows how many files are done. Results appear as previews and are saved to `~/Downloads/media-tools/`. For PDF merges, the order of the file list is the page order; use the arrows to rearrange.

The app is a small local web page served by `gui/app.py` on `127.0.0.1` with a random per-launch token and a Host-header check (against DNS rebinding), shown in a native GTK window. It calls the same command-line tools described below and stops when the window closes.

## Command line

### upscale

```bash
upscale photo.jpg                          # -> photo_x4.jpg
upscale art.png -m anime -s 2 -f webp      # -> art_x2.webp
upscale ~/Pictures/trip -s 3 -o ~/out/     # whole folder
upscale big.png --max-size 4000            # cap the longest edge
```

Options: `-s 2|3|4`, `-m photo|anime`, `-f png|jpg|webp`, `-o PATH`, `--max-size PX`, `-q QUALITY`, `-y` to replace existing files. Phone photos are turned upright using their EXIF orientation, and colour profiles are kept. Blank inputs (fully transparent or one solid colour) are rejected with a message. Batches overlap CPU work (decoding, resizing, saving) across images while the GPU runs one image at a time.

### imgconvert

```bash
imgconvert IMG_1234.HEIC -f jpg
imgconvert ~/Pictures/iphone -f jpg -o ~/jpgs/
imgconvert logo.png -f webp -q 80
```

Options: `-f FORMAT` (required), `-o PATH`, `-q QUALITY` (default 92), `-y` to replace existing files. Transparent images are flattened onto white for JPG and BMP. Batches convert one file per CPU core in parallel.

### pdftool

```bash
pdftool merge cover.pdf slides.pptx photo.jpg      # -> merged.pdf, in the order given
pdftool split thesis.pdf --at 5,12                 # parts starting at pages 1, 5 and 12
pdftool split scan.pdf --each                      # one file per page
pdftool pages report.pdf 3-5,1                     # keep pages 3, 4, 5, then 1
pdftool delete report.pdf 2,7-9
pdftool rotate scan.pdf 90 -p 2-3                  # clockwise; use -90 for counter-clockwise
pdftool compress big.pdf --level ebook             # screen (72 dpi), ebook (150), printer (300)
pdftool topdf lecture.pptx notes.docx              # one PDF each, via LibreOffice
pdftool toimages slides.pdf --dpi 200 -f jpg       # -> slides_pages/page-001.jpg ...
pdftool text paper.pdf                             # -> paper.txt
pdftool images paper.pdf                           # -> paper_images/
pdftool ocr scan.pdf -l eng                        # -> scan_ocr.pdf (needs ocrmypdf)
```

Page lists are 1-based: `1-3,5`, open-ended `8-`, reversed `10-1`. Default outputs are written next to the input and never overwrite anything (`merged (2).pdf` and so on). An explicit `-o` path that already exists needs `-y`, and `-o` can never be the input file itself. Commands that take several files (`compress`, `topdf`, `toimages`, `text`, `images`, `ocr`) process them in parallel and print `[done/total]` as each finishes; one failed file does not stop the rest. `compress` keeps the original and writes nothing if the result would not be smaller.

## Tests

```bash
upscale/test_upscale.py
convert/test_imgconvert.py
pdf/test_pdftool.py
gui/test_app.py
```

Each builds its own sample files in a temporary folder. They cover every command, page order, EXIF rotation, HEIC round trips, transparency, overwrite guards, parallel batches with a failing file, and the app's input validation, Host check, and job progress. `test_upscale.py` swaps the GPU binary for a small stand-in, so it runs without a GPU.

## Layout

```
upscale/    upscale.py (wraps realesrgan-ncnn-vulkan), test_upscale.py
convert/    imgconvert.py, test_imgconvert.py
pdf/        pdftool.py, test_pdftool.py
gui/        app.py (local server + GTK window), index.html, icon.svg, test_app.py
install.sh  installs everything above
```

`imgconvert.py` and `pdftool.py` are [uv scripts](https://docs.astral.sh/uv/guides/scripts/) that declare their own dependencies (Pillow, pillow-heif, PyMuPDF), so nothing is installed into the system Python.

## Limitations

- Animated GIFs and multi-image HEIC files keep only the first frame when converted.
- Images merged into a PDF ignore EXIF rotation; convert phone photos with `imgconvert` first if they come out sideways.
- EXIF metadata, including GPS location, is kept by `imgconvert`.
- Very large images may exceed GPU memory when upscaling.

## License

The code in this repository is released under the MIT License. Real-ESRGAN and its models are licensed under the BSD 3-Clause License by Xintao Wang and contributors; they are downloaded at install time and not redistributed here. PyMuPDF, which `pdftool` downloads at run time, is AGPL-3.0 licensed.
