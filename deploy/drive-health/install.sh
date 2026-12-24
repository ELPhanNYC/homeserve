#!/bin/bash
# Installs the timer that feeds the home page's Drive health card.
#   sudo bash deploy/drive-health/install.sh
# Run it again after updating to refresh the installed copy.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo." >&2
    exit 1
fi
if ! command -v smartctl >/dev/null; then
    echo "smartctl is missing. Install it first:" >&2
    echo "  sudo apt install --no-install-recommends smartmontools" >&2
    exit 1
fi

install -D -m 755 collect.py /usr/local/lib/homeserve/drive-health.py
install -m 644 homeserve-drive-health.service homeserve-drive-health.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now homeserve-drive-health.timer

if ! systemctl start homeserve-drive-health.service; then
    echo "The first check failed. The reason is in:" >&2
    echo "  journalctl -u homeserve-drive-health" >&2
    exit 1
fi
journalctl -u homeserve-drive-health -n 5 --no-pager -o cat || true
echo "Done. Refresh the HomeServe home page to see your drives."
