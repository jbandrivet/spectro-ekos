#!/bin/sh
# Ajoute Spectro Ekos au menu des applications de l'utilisateur.
# Usage : ./installer_lanceur.sh [chemin du python]
#   par défaut : venv/bin/python de ce dossier s'il existe, sinon python3
set -e
ICI=$(cd "$(dirname "$0")" && pwd)
PY=${1:-}
if [ -z "$PY" ]; then
    if [ -x "$ICI/venv/bin/python" ]; then PY="$ICI/venv/bin/python"; else PY=$(command -v python3); fi
fi
DEST="$HOME/.local/share/applications/spectro-ekos.desktop"
mkdir -p "$(dirname "$DEST")"
cat > "$DEST" <<FIN
[Desktop Entry]
Type=Application
Name=Spectro Ekos
Comment=Fente, guidage sur la fente et spectres avec KStars / Ekos
Exec="$PY" -I "$ICI/main.py"
Icon=$ICI/spectro-ekos.svg
Terminal=false
Categories=Education;Science;Astronomy;
StartupWMClass=spectro-ekos
FIN
echo "Lanceur ajouté au menu : $DEST"
