#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="gemini-wsl-mcp"
INSTALL_DIR="${HOME}/gemini-wsl-mcp"

echo "=== Stopping and disabling systemd units ==="
sudo systemctl disable --now "${SERVICE_NAME}-watchdog.timer" 2>/dev/null || true
sudo systemctl disable --now "${SERVICE_NAME}.service" 2>/dev/null || true

echo "=== Removing systemd unit files ==="
sudo rm -f "/etc/systemd/system/${SERVICE_NAME}.service"
sudo rm -f "/etc/systemd/system/${SERVICE_NAME}-watchdog.service"
sudo rm -f "/etc/systemd/system/${SERVICE_NAME}-watchdog.timer"
sudo systemctl daemon-reload

if command -v tailscale >/dev/null 2>&1; then
    echo "=== Disabling Tailscale Funnel (if active in WSL2) ==="
    sudo tailscale funnel --https=443 off 2>/dev/null || true
fi

echo "Done! Code and config in ${INSTALL_DIR} and ~/.config/${SERVICE_NAME} were preserved."
echo "To remove them completely, run: rm -rf ${INSTALL_DIR} ~/.config/${SERVICE_NAME}"
