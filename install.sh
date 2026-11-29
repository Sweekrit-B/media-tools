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
chmod +x upscale/upscale.py convert/imgconvert.py pdf/pdftool.py gui/app.py
mkdir -p ~/.local/bin
ln -sf "$APP/upscale/upscale.py" ~/.local/bin/upscale
ln -sf "$APP/convert/imgconvert.py" ~/.local/bin/imgconvert
ln -sf "$APP/pdf/pdftool.py" ~/.local/bin/pdftool
ln -sf "$APP/gui/app.py" ~/.local/bin/media-tools
# Fetch Python dependencies now, not on the first right-click.
"$UV" run --quiet --script convert/imgconvert.py --help > /dev/null
"$UV" run --quiet --script pdf/pdftool.py --help > /dev/null

# 3. App menu entry.
mkdir -p ~/.local/share/applications
cat > ~/.local/share/applications/media-tools.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Media Tools
Comment=Upscale and convert images; merge, split, compress and convert PDFs
Exec="$APP/gui/app.py"
Icon=$APP/gui/icon.svg
Terminal=false
Categories=Graphics;Utility;
Keywords=pdf;image;upscale;convert;heic;merge;compress;
StartupWMClass=media-tools
EOF
update-desktop-database ~/.local/share/applications 2>/dev/null || true

# 4. Nautilus: right-click -> Scripts -> Images / PDF -> ...
S=~/.local/share/nautilus/scripts
# Remove scripts left by the older standalone image-upscaler / image-converter installs.
rm -f "$S/Upscale 4x (photo)" "$S/Upscale 4x (anime)" "$S/Convert to JPG" "$S/Convert to PNG" "$S/Convert to WEBP"
mkdir -p "$S/Images" "$S/PDF"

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
IC=("$UV" run --quiet --script "$APP/convert/imgconvert.py")
PT=("$UV" run --quiet --script "$APP/pdf/pdftool.py")
script "$S/Images/Upscale 4x (photo)" "Upscale" "${UP[@]}" -m photo
script "$S/Images/Upscale 4x (art, anime)" "Upscale" "${UP[@]}" -m anime
for fmt in jpg png webp; do
  script "$S/Images/Convert to ${fmt^^}" "Convert to ${fmt^^}" "${IC[@]}" -f "$fmt"
done
script "$S/PDF/Merge into one PDF" "Merge" "${PT[@]}" merge
script "$S/PDF/Compress" "Compress" "${PT[@]}" compress
script "$S/PDF/Convert to PDF" "Convert to PDF" "${PT[@]}" topdf
script "$S/PDF/Pages to images" "Pages to images" "${PT[@]}" toimages

echo "Installed: upscale, imgconvert, pdftool, media-tools (also in your app menu as Media Tools)."
command -v ocrmypdf > /dev/null || echo "Optional: sudo apt install ocrmypdf   # enables pdftool ocr"
