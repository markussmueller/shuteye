#!/bin/sh
# Removes the root helper. Runs as root, only through the admin prompt that `msm-front-light uninstall`
# shows, after the CLI has stopped the watcher and set the front light back. Leaves nothing of the helper behind.
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH

label=msm.front-light-helper
[ "$(id -u)" = 0 ] || { echo "msm-front-light: needs the admin prompt (msm-front-light uninstall)" >&2; exit 1; }
launchctl bootout "system/$label" 2>/dev/null || true
rm -f "/Library/LaunchDaemons/$label.plist" /Library/PrivilegedHelperTools/msm-front-light-helper \
  /Library/PrivilegedHelperTools/msm-front-light-helper.sha256 /var/run/msm-front-light.sock
echo "removed $label"
