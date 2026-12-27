#!/usr/bin/env bash
set -euo pipefail
src="$(cd -- "$(dirname -- "$0")" && pwd)"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
config="${XDG_CONFIG_HOME:-$HOME/.config}"
lib="$HOME/.local/lib/fundo-tech"
bin="$HOME/.local/bin"
uuid="fundo-tech@fundo-tech.local"
ext="$data/gnome-shell/extensions/$uuid"
mkdir -p "$lib" "$bin" "$ext" "$data/applications" "$data/icons/hicolor/scalable/apps" "$config/systemd/user"
for file in controller.py desktop_player.py adaptive_quality.py native_fallback.py; do
  install -m 644 "$src/$file" "$lib/$file"
done
install -m 644 "$src/extension.js" "$src/metadata.json" "$ext/"
install -m 644 "$src/fundo-tech.svg" "$data/icons/hicolor/scalable/apps/fundo-tech.svg"
cat > "$bin/fundo-tech" <<'SCRIPT'
#!/usr/bin/env bash
exec /usr/bin/python3 "$HOME/.local/lib/fundo-tech/controller.py" "$@"
SCRIPT
chmod +x "$bin/fundo-tech"
cat > "$data/applications/fundo-tech.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Fundo Tech
Comment=Personalize a área de trabalho com fotos e vídeos
Exec="$bin/fundo-tech"
Icon=fundo-tech
Terminal=false
Categories=Settings;DesktopSettings;
DESKTOP
cat > "$config/systemd/user/fundo-tech-player.service" <<'UNIT'
[Unit]
Description=Fundo Tech - reprodução da área de trabalho
PartOf=graphical-session.target
After=graphical-session.target

[Service]
Type=simple
Environment=GDK_BACKEND=x11
ExecStart=/usr/bin/python3 %h/.local/lib/fundo-tech/desktop_player.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
UNIT
systemctl --user daemon-reload || true
echo "Fundo Tech instalado. Encerre e inicie a sessão do GNOME para carregar a extensão."
