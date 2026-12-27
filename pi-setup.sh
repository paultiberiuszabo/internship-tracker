#!/bin/bash
# One-time system settings for the internship tracker. Run with sudo.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run it with sudo."; exit 1; }
CON=$(nmcli -g GENERAL.CONNECTION device show wlan0)
[ -n "$CON" ] || { echo "Wi-Fi connection not found."; exit 1; }
GW=$(ip route show default dev wlan0 | awk '{print $3; exit}')
echo "1/3 Using your router for website lookups..."
nmcli connection modify "$CON" ipv4.dns "$GW 1.1.1.1" ipv4.ignore-auto-dns yes
tailscale set --accept-dns=false
nmcli device reapply wlan0 >/dev/null
sleep 4
echo "2/3 Letting the tracker run when you are not logged in..."
loginctl enable-linger "$SUDO_USER"
echo "3/3 Testing..."
for h in claude.ai api.telegram.org; do getent ahostsv4 "$h" >/dev/null && echo "  $h: works" || { echo "  $h: FAILED"; cat /etc/resolv.conf; exit 1; }; done
echo "DONE"
