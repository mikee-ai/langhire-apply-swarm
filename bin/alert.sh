#!/usr/bin/env bash
# Swarm alert channel. Always logs; pushes to ntfy.sh if NTFY_TOPIC set.
MSG="$*"; TS="$(date '+%F %T')"
echo "$TS  $MSG" >> "$HOME/langhire-swarm/logs/alerts.log"
CFG="$HOME/langhire-swarm/config.env"; [ -f "$CFG" ] && . "$CFG"
if [ -n "${NTFY_TOPIC:-}" ]; then
  curl -s -m 10 -H "Title: LangHire swarm" -d "$MSG" "https://ntfy.sh/${NTFY_TOPIC}" >/dev/null 2>&1 || true
fi
