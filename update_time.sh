#!/bin/bash
trap 'exit 2' ERR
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

# Set the time zone (change if necessary)
TIMEZONE="Europe/Berlin"

# Root check
if [[ $EUID -ne 0 ]]; then
    echo "This script must be run as root."
    exit 2
fi

echo "=== Time Synchronization ==="

# Use systemd-timesyncd or ntpdate
if command -v timedatectl &> /dev/null; then
    echo "Setting time zone to $TIMEZONE..."
    timedatectl set-timezone "$TIMEZONE"

    echo "Enabling NTP synchronization..."
    timedatectl set-ntp true

    # Wait briefly for synchronization to start
    sleep 3

    echo ""
    echo "Current status:"
    timedatectl status
else
    echo "timedatectl not found, trying ntpdate..."

    if ! command -v ntpdate &> /dev/null; then
        apt-get install -y ntpdate
    fi

    ntpdate pool.ntp.org
fi

echo ""
echo "Current system time: $(date)"
