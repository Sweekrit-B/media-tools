#!/usr/bin/env bash
# Installs the media-tools commands, the Media Tools desktop app, and
# right-click scripts for GNOME Files (Nautilus).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
APP="$PWD"
UV="$(command -v uv || true)"
[ -n "$UV" ] || { echo "uv not found: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }

# 1. Real-ESRGAN binary for the upscaler (about 45 MB, not stored in git).
if [ ! -x upscale/vendor/re/realesrgan-ncnn-vulkan ]; then
  mkdir -p upscale/vendor
  curl -fSL -o upscale/vendor/re.zip \
    https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-ubuntu.zip
  unzip -q -o upscale/vendor/re.zip -d upscale/vendor/re && rm upscale/vendor/re.zip
  chmod +x upscale/vendor/re/realesrgan-ncnn-vulkan
fi

# 2. Commands in ~/.local/bin.
chmod +x upscale/upscale.py convert/imgconvert.py pdf/pdftool.py gui/app.py fit/fit.py video/vidtool.py \
  cutout/cutout.py transcribe/transcribe.py
mkdir -p ~/.local/bin
ln -sf "$APP/upscale/upscale.py" ~/.local/bin/upscale
ln -sf "$APP/convert/imgconvert.py" ~/.local/bin/imgconvert
ln -sf "$APP/pdf/pdftool.py" ~/.local/bin/pdftool
ln -sf "$APP/gui/app.py" ~/.local/bin/media-tools
ln -sf "$APP/fit/fit.py" ~/.local/bin/fit
ln -sf "$APP/video/vidtool.py" ~/.local/bin/vidtool
ln -sf "$APP/cutout/cutout.py" ~/.local/bin/cutout
ln -sf "$APP/transcribe/transcribe.py" ~/.local/bin/transcribe
# Fetch Python dependencies now, not on the first right-click.
"$UV" run --quiet --script convert/imgconvert.py --help > /dev/null
"$UV" run --quiet --script pdf/pdftool.py --help > /dev/null
echo "Fetching background-removal and transcription libraries (about 1.5 GB, first install only)..."
"$UV" run --quiet --script cutout/cutout.py --help > /dev/null
"$UV" run --quiet --script transcribe/transcribe.py --help > /dev/null

# 3. App menu entry.
mkdir -p ~/.local/share/applications
cat > ~/.local/share/applications/media-tools.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Media Tools
Comment=Upscale, convert, cut out and fit images; edit PDFs; shrink videos; transcribe audio
Exec="$APP/gui/app.py" %F
Icon=$APP/gui/icon.svg
Terminal=false
Categories=Graphics;Utility;
Keywords=pdf;image;upscale;convert;heic;merge;compress;wallpaper;background;video;gif;transcribe;subtitles;
StartupWMClass=media-tools
EOF
update-desktop-database ~/.local/share/applications 2>/dev/null || true

# 4. Nautilus: right-click -> Scripts -> Images / PDF -> ...
S=~/.local/share/nautilus/scripts
# Remove scripts left by the older standalone image-upscaler / image-converter installs.
rm -f "$S/Upscale 4x (photo)" "$S/Upscale 4x (anime)" "$S/Convert to JPG" "$S/Convert to PNG" "$S/Convert to WEBP"
mkdir -p "$S/Images" "$S/PDF" "$S/Audio & video"

script() {  # script <path> <title> <command args...>; args are shell-quoted so paths with spaces work
  local f="$1" title="$2"; shift 2
  local cmd; cmd="$(printf '%q ' "$@")"
  cat > "$f" <<EOF
#!/usr/bin/env bash
mapfile -t files <<< "\$NAUTILUS_SCRIPT_SELECTED_FILE_PATHS"
cd "\$(dirname "\${files[0]}")"
if out=\$($cmd "\${files[@]}" 2>&1); then
  notify-send "$title: done" "\$out"
else
  notify-send -u critical "$title: failed" "\$out"
fi
EOF
  chmod +x "$f"
}
UP=(python3 "$APP/upscale/upscale.py")
FIT=(python3 "$APP/fit/fit.py")
VT=(python3 "$APP/video/vidtool.py")
CO=("$UV" run --quiet --script "$APP/cutout/cutout.py")
TR=("$UV" run --quiet --script "$APP/transcribe/transcribe.py")
IC=("$UV" run --quiet --script "$APP/convert/imgconvert.py")
PT=("$UV" run --quiet --script "$APP/pdf/pdftool.py")
script "$S/Images/Upscale 4x (photo)" "Upscale" "${UP[@]}" -m photo
script "$S/Images/Upscale 4x (art, anime)" "Upscale" "${UP[@]}" -m anime
for fmt in jpg png webp; do
  script "$S/Images/Convert to ${fmt^^}" "Convert to ${fmt^^}" "${IC[@]}" -f "$fmt"
done
script "$S/Images/Remove background" "Remove background" "${CO[@]}"
script "$S/Images/Fit to phone wallpaper" "Wallpaper" "${FIT[@]}" --size phone
script "$S/Audio & video/Shrink to 10 MB" "Shrink" "${VT[@]}" shrink --target-mb 10 --
script "$S/Audio & video/Make GIF" "GIF" "${VT[@]}" gif --
script "$S/Audio & video/Transcribe" "Transcribe" "${TR[@]}"
script "$S/PDF/Merge into one PDF" "Merge" "${PT[@]}" merge
script "$S/PDF/Compress" "Compress" "${PT[@]}" compress
script "$S/PDF/Convert to PDF" "Convert to PDF" "${PT[@]}" topdf
script "$S/PDF/Pages to images" "Pages to images" "${PT[@]}" toimages

# Open the selection in the app (no notification: the window is the feedback).
cat > "$S/Open in Media Tools" <<EOF
#!/usr/bin/env bash
mapfile -t files <<< "\$NAUTILUS_SCRIPT_SELECTED_FILE_PATHS"
exec $(printf '%q' "$APP/gui/app.py") "\${files[@]}"
EOF
chmod +x "$S/Open in Media Tools"

echo "Installed: upscale, imgconvert, pdftool, fit, vidtool, cutout, transcribe, media-tools (app menu: Media Tools)."
command -v ocrmypdf > /dev/null || echo "Optional: sudo apt install ocrmypdf   # enables pdftool ocr"
