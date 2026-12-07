#!/usr/bin/env bash
# Start the dashboard (systemd --user service) if needed and open it in the default browser.
# Usage: open-dashboard.sh [stop]
set -euo pipefail

SERVICE=discgolf-dashboard.service
URL=http://127.0.0.1:8765/

notify() { command -v notify-send >/dev/null && notify-send -a "Frisbeegolfkisat" -i "$(dirname "$0")/../assets/icon.svg" "$1" "${2:-}" || true; }

if [[ "${1:-}" == "stop" ]]; then
    systemctl --user stop "$SERVICE"
    notify "Frisbeegolfkisat pysäytetty"
    exit 0
fi

if ! systemctl --user cat "$SERVICE" >/dev/null 2>&1; then
    notify "Palvelua ei ole asennettu" "Katso README: Työpöytäkuvake"
    exit 1
fi

systemctl --user start "$SERVICE"

# Wait up to 30 s for the server to answer.
for _ in $(seq 1 60); do
    if curl -sf -o /dev/null "${URL}api/status"; then
        exec xdg-open "$URL"
    fi
    sleep 0.5
done

notify "Frisbeegolfkisat ei käynnistynyt" "journalctl --user -u $SERVICE"
exit 1
