#!/bin/sh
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

# 1. Prompt for sender
read -p "Please enter the sender email address: " SENDER

# 2. Prompt for recipient
read -p "Please enter the recipient email address: " RECIPIENT

# 3. Prompt for subject
read -p "Please enter the subject: " SUBJECT

# 4. Prompt for body
echo "Please enter the email body (press CTRL+D on an empty line to finish):"
BODY=$(cat)

# Clear the screen
clear

# 5. Display data for review
echo "========================================="
echo "         EMAIL SUMMARY         "
echo "========================================="
echo "From:    $SENDER"
echo "To:      $RECIPIENT"
echo "Subject: $SUBJECT"
echo "-----------------------------------------"
echo "Body:"
echo "$BODY"
echo "========================================="
echo ""

# 6. Prompt for send confirmation
read -p "Do you want to send this email now? (y/n): " CONFIRM

if [ "$CONFIRM" = "y" ] || [ "$CONFIRM" = "Y" ]; then
    echo "Starting direct delivery over the standard internet connection..."
    
    # Format the email and pipe it into the Docker container
    (
        echo "From: $SENDER"
        echo "To: $RECIPIENT"
        echo "Subject: $SUBJECT"
        echo ""
        echo "$BODY"
    ) | docker run --rm -i \
        -e SENDER="$SENDER" \
        -e RECIPIENT="$RECIPIENT" \
        alpine:latest sh -c '
            # Install required packages for DNS lookup and email delivery
            apk add --no-cache bind-tools curl >/dev/null 2>&1
            
            # Extract the recipient domain (everything after @)
            DOMAIN="${RECIPIENT#*@}"
            echo "Looking up the mail server (MX record) for $DOMAIN..."
            
            # Read the MX record with the highest priority
            MX=$(dig +short MX "$DOMAIN" | sort -n | awk "{print \$2}" | sed "s/\.$//" | head -n 1)
            
            # Fall back to an A record if no MX record exists
            if [ -z "$MX" ]; then
                MX=$(dig +short A "$DOMAIN" | head -n 1)
            fi
            
            if [ -z "$MX" ]; then
                echo "Error: No mail server found for $DOMAIN."
                exit 2
            fi
            
            echo "Connecting to recipient server: $MX on port 25..."
            
            # Send the email directly to the server with curl from stdin (-)
            curl -s -v --url "smtp://$MX:25" \
                 --mail-from "$SENDER" \
                 --mail-rcpt "$RECIPIENT" \
                 --upload-file -
        '

    # Check whether the command succeeded
    if [ $? -eq 0 ]; then
        echo "Success: The email was delivered directly to the recipient server!"
    else
        echo "Error: Delivery failed."
        exit 2
    fi
else
    echo "Canceled: The email was NOT sent."
fi
