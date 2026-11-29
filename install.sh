#!/usr/bin/env bash
# Installs the `imgconvert` command and Nautilus right-click scripts.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
APP="$PWD"
UV="$(command -v uv || true)"
[ -n "$UV" ] || { echo "uv not found: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }

chmod +x imgconvert.py
mkdir -p ~/.local/bin
ln -sf "$APP/imgconvert.py" ~/.local/bin/imgconvert
"$UV" run --quiet --script imgconvert.py --help > /dev/null  # fetch dependencies now, not on first right-click

# Nautilus: right-click image(s) -> Scripts -> Convert to ...
SCRIPTS=~/.local/share/nautilus/scripts
mkdir -p "$SCRIPTS"
for fmt in jpg png webp; do
  f="$SCRIPTS/Convert to ${fmt^^}"
  cat > "$f" <<EOF
#!/usr/bin/env bash
mapfile -t files <<< "\$NAUTILUS_SCRIPT_SELECTED_FILE_PATHS"
if out=\$("$UV" run --quiet --script "$APP/imgconvert.py" -f $fmt "\${files[@]}" 2>&1); then
  notify-send "Converted to ${fmt^^}" "\$out"
else
  notify-send -u critical "Convert to ${fmt^^}: some files failed" "\$out"
fi
EOF
  chmod +x "$f"
done

echo "Installed. Try: imgconvert --help"
