#!/usr/bin/env bash
# Installs the `upscale` command and Nautilus right-click scripts.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
APP="$PWD"

if [ ! -x vendor/re/realesrgan-ncnn-vulkan ]; then
  mkdir -p vendor
  curl -fSL -o vendor/re.zip \
    https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-ubuntu.zip
  unzip -q -o vendor/re.zip -d vendor/re && rm vendor/re.zip
  chmod +x vendor/re/realesrgan-ncnn-vulkan
fi

chmod +x upscale.py
mkdir -p ~/.local/bin
ln -sf "$APP/upscale.py" ~/.local/bin/upscale

# Nautilus: right-click image(s) -> Scripts -> Upscale ...
SCRIPTS=~/.local/share/nautilus/scripts
mkdir -p "$SCRIPTS"
for model in photo anime; do
  f="$SCRIPTS/Upscale 4x ($model)"
  cat > "$f" <<EOF
#!/usr/bin/env bash
mapfile -t files <<< "\$NAUTILUS_SCRIPT_SELECTED_FILE_PATHS"
notify-send "Upscaling \${#files[@]} image(s)" "model: $model"
if out=\$("$APP/upscale.py" -m $model "\${files[@]}" 2>&1); then
  notify-send "Upscale done" "\$out"
else
  notify-send -u critical "Upscale failed" "\$out"
fi
EOF
  chmod +x "$f"
done

echo "Installed. Try: upscale --help"
