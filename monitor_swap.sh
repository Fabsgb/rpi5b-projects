#!/usr/bin/env bash
#
# Copyright (C) 2026  Fabsgb (https://github.com/Fabsgb, https://codeberg.org/Fabsgb)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#

# KONFIGURATION
THRESHOLD="${THRESHOLD:-50}"                      # Schwellenwert in Prozent
LOG_FILE="${LOG_FILE:-/home/server/swap.log}"     # Pfad zur Logdatei
SLEEP_TIME="${SLEEP_TIME:-10}"                    # Intervall in Sekunden
MEMINFO_FILE="${MEMINFO_FILE:-/proc/meminfo}"
MAX_CHECKS="${MAX_CHECKS:-0}"

if [[ ! "$MAX_CHECKS" =~ ^[0-9]+$ ]]; then
    echo "MAX_CHECKS must be a non-negative integer." >&2
    exit 2
fi
if [[ ! "$THRESHOLD" =~ ^[0-9]+$ || "$THRESHOLD" -gt 100 ]]; then
    echo "THRESHOLD must be an integer from 0 to 100." >&2
    exit 2
fi
if [[ ! "$SLEEP_TIME" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
    echo "SLEEP_TIME must be a non-negative number." >&2
    exit 2
fi
if [[ ! -r "$MEMINFO_FILE" ]]; then
    echo "Cannot read MEMINFO_FILE: $MEMINFO_FILE" >&2
    exit 2
fi

check_count=0

# Endlosschleife für die Überwachung
while [[ "$MAX_CHECKS" -eq 0 || "$check_count" -lt "$MAX_CHECKS" ]]; do
    # Direktes Auslesen der Swap-Werte aus /proc/meminfo ohne externe Tools
    while read -r key value unit; do
        case "$key" in
            SwapTotal:) swap_total=$value ;;
            SwapFree:)  swap_free=$value ;;
        esac
    done < "$MEMINFO_FILE"

    # Berechnung nur ausführen, wenn Swap konfiguriert ist
    if [[ -n "$swap_total" && "$swap_total" -gt 0 ]]; then
        # Genutzten Swap berechnen
        swap_used=$((swap_total - swap_free))
        
        # Prozentualen Anteil berechnen (Ganzzahl-Arithmetik für maximale Effizienz)
        swap_pct=$(( (swap_used * 100) / swap_total ))

        # Schwellenwert-Filterung
        if [ "$swap_pct" -gt "$THRESHOLD" ]; then
            # Zeitstempel generieren und effizient in Datei schreiben
            timestamp=$(date --iso-8601=seconds)
            if ! echo "[$timestamp] WARNING: Swap usage is at ${swap_pct}% (Total: ${swap_total}kB, Free: ${swap_free}kB)" >> "$LOG_FILE"; then
                echo "Cannot write to LOG_FILE: $LOG_FILE" >&2
                exit 2
            fi
        fi
    fi

    ((check_count += 1))

    # Pausieren bis zum nächsten Check
    if [[ "$MAX_CHECKS" -gt 0 && "$check_count" -ge "$MAX_CHECKS" ]]; then
        break
    fi
    sleep "$SLEEP_TIME"
done
