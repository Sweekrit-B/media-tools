# image-upscaler

A small Linux command-line tool and GNOME Files (Nautilus) right-click action for upscaling images with [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN). It wraps the official `realesrgan-ncnn-vulkan` build, so it runs on any Vulkan-capable GPU without installing PyTorch.

## Features

- 2x, 3x, or 4x upscaling
- Two models: `photo` (`realesrgan-x4plus`) for real-world images, `anime` (`realesrgan-x4plus-anime`) for drawings, art, and screenshots
- Output as PNG, JPG, or WebP, with adjustable quality
- Optional cap on the longest output edge
- Batch mode: pass several files or whole folders
- Right-click "Upscale 4x (photo)" / "Upscale 4x (anime)" in Nautilus, with desktop notifications

## Requirements

- Linux with a Vulkan driver (tested on an NVIDIA RTX 4070 Laptop GPU, Ubuntu GNOME)
- Python 3 with Pillow (`python3-pil` on Ubuntu)
- `curl` and `unzip` for the installer; `notify-send` for the right-click notifications

## Install

```bash
git clone git@github.com:Sweekrit-B/image-upscaler.git
cd image-upscaler
./install.sh
```

The installer:

1. Downloads the Real-ESRGAN ncnn-vulkan release (about 45 MB) into `vendor/re/`.
2. Symlinks `upscale` into `~/.local/bin` (make sure that directory is on your `PATH`).
3. Adds two scripts to `~/.local/share/nautilus/scripts/`.

If the Scripts menu does not appear in Files, restart Nautilus with `nautilus -q`.

## Usage

```bash
upscale photo.jpg                          # -> photo_x4.jpg next to the original
upscale art.png -m anime -s 2 -f webp      # -> art_x2.webp
upscale ~/Pictures/trip -s 3 -o ~/out/     # every image in the folder, into ~/out/
upscale big.png --max-size 4000            # cap the longest edge at 4000 px
upscale in.png -o result.png               # explicit output file
```

| Option | Default | Description |
|---|---|---|
| `-s, --scale {2,3,4}` | `4` | Upscale factor |
| `-m, --model {photo,anime}` | `photo` | Model to use |
| `-f, --format {png,jpg,webp}` | input's format | Output format |
| `-o, --output PATH` | next to input | Output file (single input) or folder |
| `--max-size N` | none | Cap the longest output edge in pixels |
| `-q, --quality N` | `95` | JPG/WebP quality |

The command exits with status 1 if any image fails.

## How it works

Both models are native 4x. `upscale.py` always runs the model at 4x, then uses Pillow to downscale with Lanczos when a smaller scale or `--max-size` is requested, and to convert the output format. Images with transparency are flattened to RGB when saved as JPG.

## Limitations

- Very large inputs may exceed GPU memory; the ncnn binary tiles automatically, but this has not been tested on large images.
- No face restoration (GFPGAN would require PyTorch).

## License

The wrapper scripts in this repository are provided as-is. Real-ESRGAN and its models are licensed under the BSD 3-Clause License by Xintao Wang and contributors; they are downloaded at install time and not redistributed here.
