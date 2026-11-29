# image-converter

A small Linux command-line tool and GNOME Files (Nautilus) right-click action for converting images between HEIC, JPG, PNG, WebP, AVIF, TIFF, BMP, and GIF. Built on [Pillow](https://python-pillow.org/) and [pillow-heif](https://github.com/bigcat88/pillow_heif).

## Features

- Reads and writes HEIC, JPG, PNG, WebP, AVIF, TIFF, BMP, and GIF
- Applies EXIF rotation to the pixels, so iPhone photos stay upright in every viewer
- Keeps the ICC colour profile (for example Display P3 on iPhone photos) and EXIF metadata
- Flattens transparency onto white when writing formats without alpha (JPG, BMP)
- Batch mode: pass several files or whole folders
- Never overwrites an existing file unless you pass `-y`
- Right-click "Convert to JPG / PNG / WebP" in Nautilus, with desktop notifications

## Requirements

- Linux
- [uv](https://docs.astral.sh/uv/), which installs Pillow and pillow-heif into its own cache on first run (no system packages or sudo needed)
- `notify-send` for the right-click notifications

## Install

```bash
git clone git@github.com:Sweekrit-B/image-converter.git
cd image-converter
./install.sh
```

The installer symlinks `imgconvert` into `~/.local/bin` (make sure that directory is on your `PATH`), pre-fetches the Python dependencies, and adds three scripts to `~/.local/share/nautilus/scripts/`. If the Scripts menu does not appear in Files, restart Nautilus with `nautilus -q`.

## Usage

```bash
imgconvert IMG_1234.HEIC -f jpg                    # -> IMG_1234.jpg next to the original
imgconvert ~/Pictures/iphone -f jpg -o ~/jpgs/     # every image in the folder, into ~/jpgs/
imgconvert logo.png -f webp -q 80                  # smaller WebP
imgconvert photo.jpg -f png -o cover.png           # explicit output file
```

| Option | Default | Description |
|---|---|---|
| `-f, --format` | required | `heic`, `jpg`, `png`, `webp`, `avif`, `tiff`, `bmp`, or `gif` |
| `-o, --output PATH` | next to input | Output file (single input) or folder |
| `-q, --quality N` | `92` | Quality for JPG, WebP, HEIC, and AVIF |
| `-y, --overwrite` | off | Replace output files that already exist |

The command exits with status 1 if any file fails or is skipped because its output already exists.

## Tests

```bash
./test_imgconvert.py
```

Round-trips a test image through every format and checks rotation, HEIC decoding, transparency flattening, and the overwrite guard.

## Limitations

- Animated GIFs and multi-image HEIC files keep only the first frame.
- EXIF metadata, including GPS location, is copied to the output. Strip it with another tool before sharing if that matters.
