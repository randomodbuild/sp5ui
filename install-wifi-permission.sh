#!/bin/sh
# Lets the printer's touch screen (sp5ui, running inside the Klipper
# service) scan for Wi-Fi networks and join them.
#
# NetworkManager only lets logged-in desktop users change Wi-Fi without a
# password; Klipper is a background service, so it is refused. This
# installs a polkit rule allowing the user Klipper runs as (normally "pi")
# exactly three NetworkManager actions, without a password:
#   - wifi.scan                look for networks
#   - network-control          switch between saved connections
#   - settings.modify.system   add, change and delete saved connections
# Anything else (sudo, systemd, other system settings) is unchanged.
#
# Usage (from this folder):
#   ./install-wifi-permission.sh            (asks for your sudo password)
#   ./install-wifi-permission.sh --remove   (undo)
set -e

RULE=/etc/polkit-1/rules.d/50-sp5ui-wifi.rules

if [ "$1" = "--remove" ]; then
    sudo rm -f "$RULE"
    echo "Removed $RULE. The screen can show Wi-Fi status but no longer change it."
    exit 0
fi

# the user the Klipper service runs as; else whoever ran this script
KUSER=$(systemctl show -p User --value klipper.service 2>/dev/null || true)
[ -n "$KUSER" ] || KUSER=${SUDO_USER:-$(id -un)}
case "$KUSER" in
    root|"") echo "Klipper's user could not be determined (got '$KUSER'); stopping." >&2
             exit 1 ;;
    *[!a-zA-Z0-9._-]*) echo "Unexpected user name '$KUSER'; stopping." >&2
             exit 1 ;;
esac
if ! command -v nmcli >/dev/null 2>&1; then
    echo "NetworkManager (nmcli) is not installed; nothing to do." >&2
    exit 1
fi

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<EOF
// Installed by sp5ui's install-wifi-permission.sh for the sp5ui touch
// screen. Lets processes running as user "$KUSER" scan for Wi-Fi networks
// and add, change and switch NetworkManager connections without a
// password. Delete this file (or run the script with --remove) to undo.
polkit.addRule(function(action, subject) {
    if (subject.user == "$KUSER" &&
        (action.id == "org.freedesktop.NetworkManager.wifi.scan" ||
         action.id == "org.freedesktop.NetworkManager.network-control" ||
         action.id == "org.freedesktop.NetworkManager.settings.modify.system")) {
        return polkit.Result.YES;
    }
});
EOF

echo "Installing $RULE for user '$KUSER' (sudo may ask for your password)..."
sudo install -m 0644 -o root -g root "$tmp" "$RULE"

# polkit reloads rules by itself; give it a moment, then check as that user
sleep 2
check() {
    if [ "$(id -un)" = "$KUSER" ]; then
        nmcli -t -f PERMISSION,VALUE general permissions
    else
        sudo -u "$KUSER" nmcli -t -f PERMISSION,VALUE general permissions
    fi
}
perms=$(check)
missing=0
for p in wifi.scan network-control settings.modify.system; do
    v=$(echo "$perms" | grep "^org.freedesktop.NetworkManager.$p:" | cut -d: -f2)
    printf '  %-24s %s\n' "$p" "${v:-?}"
    [ "$v" = "yes" ] || missing=1
done
if [ $missing = 0 ]; then
    echo "Done. Open More > Wi-Fi on the printer screen."
else
    echo "The rule is installed but NetworkManager still asks for a password." >&2
    echo "Try: sudo systemctl restart polkit" >&2
    exit 1
fi
