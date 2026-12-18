#!/bin/sh
# Install Lexicon for the current user (no root needed).
set -e
SRC=$(cd "$(dirname "$0")" && pwd)
[ -f "$SRC/data/lexicon.db" ] && [ -f "$SRC/data/lexicon_en.db" ] || /usr/bin/python3 "$SRC/tools/build_db.py"
DEST="$HOME/.local/share/lexicon"
mkdir -p "$DEST" "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/scalable/apps"
rm -rf "$DEST/lexicon"; cp -r "$SRC/lexicon" "$DEST/"; rm -rf "$DEST/lexicon/__pycache__"
mkdir -p "$DEST/data"; cp "$SRC/data/lexicon.db" "$SRC/data/lexicon_en.db" "$SRC/NOTICE.md" "$DEST/data/"
cat > "$HOME/.local/bin/lexicon" <<LAUNCH
#!/bin/sh
cd "$DEST" && exec /usr/bin/python3 -m lexicon "\$@"
LAUNCH
chmod +x "$HOME/.local/bin/lexicon"
# absolute Exec: the GNOME session PATH does not include ~/.local/bin
sed "s|^Exec=.*|Exec=$HOME/.local/bin/lexicon|" "$SRC/share/app.lexicon.Lexicon.desktop" > "$HOME/.local/share/applications/app.lexicon.Lexicon.desktop"
cp "$SRC/share/app.lexicon.Lexicon.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/"
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -f -t -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
echo "Installed. Launch from the GNOME overview (search 'Lexicon') or run: lexicon"
