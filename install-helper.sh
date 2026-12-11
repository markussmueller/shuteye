#!/bin/sh
# Installs the root helper. Runs as root, only through the system's admin prompt that
# `msm-front-light install` shows; never run it with sudo yourself.
#
#   install-helper.sh <built helper> <its sha256> <uid allowed to call it> <sha256 of sources.sha256>
#
# The CLI calls it only after every file in sources.sha256, this script included, matched; it runs this
# script's checked copy from the private folder it built the helper in, and passes the sha256 it computed of
# that build. Root copies the helper into its own folder and checks the copy against that sha256, so what
# launchd runs is exactly what was hashed, then records that sha256 and the source list's next to it, so
# doctor and every write can tell a replaced helper, or one built from older sources, from this one.
# Result, all root-owned and not writable by anyone else:
#   /Library/PrivilegedHelperTools/msm-front-light-helper          the helper (0755, no setuid)
#   /Library/PrivilegedHelperTools/msm-front-light-helper.sha256   its sha256 and the sources' (0644)
#   /Library/LaunchDaemons/msm.front-light-helper.plist            launchd job: on demand, through the socket below
#   /var/run/msm-front-light.sock                                  created by launchd, owned by <uid>, mode 0600
# The helper logs to the system log (log show --predicate 'process == "msm-front-light-helper"'), no file.
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
umask 022

label=msm.front-light-helper
bin=/Library/PrivilegedHelperTools/msm-front-light-helper
record=$bin.sha256
plist=/Library/LaunchDaemons/$label.plist
sock=/var/run/msm-front-light.sock

fail() { echo "msm-front-light: $*; nothing installed" >&2; exit 1; }

[ "$(id -u)" = 0 ] || fail "needs the admin prompt (msm-front-light install)"
[ $# -eq 4 ] || fail "usage: install-helper.sh <helper> <sha256> <uid> <sources sha256>"
src=$1 want=$2 uid=$3 sources=$4
case "$uid" in '' | *[!0-9]*) fail "uid must be a number" ;; esac
[ "$uid" -ge 500 ] && [ "$uid" -le 65000 ] || fail "uid $uid is not a person's account"
case "$want" in *[!0-9a-f]*) fail "bad sha256" ;; esac
[ ${#want} -eq 64 ] || fail "bad sha256"
case "$sources" in *[!0-9a-f]*) fail "bad sources sha256" ;; esac
[ ${#sources} -eq 64 ] || fail "bad sources sha256"
[ -f "$src" ] && [ ! -L "$src" ] || fail "no helper at $src"

# Write only into folders root alone can change: real folders, not links, owned by root, not writable by group or
# others, and no access control list that allows anyone anything (deny entries are fine). /Library and the job folder
# are checked before the helper folder is made, so nothing is written before every check has passed.
root_alone() {
  [ -d "$1" ] && [ ! -L "$1" ] || fail "$1 is not a folder"
  case "$(stat -f '%u %03Lp' "$1")" in
    "0 "[0-7][0145][0145]) ;;
    *) fail "$1 is not root's alone ($(stat -f '%Su %Sp' "$1"))" ;;
  esac
  acl=$(ls -lde "$1") || fail "cannot read the access control list of $1"
  ! printf '%s\n' "$acl" | sed 1d | grep -q ' allow ' || fail "$1 is not root's alone (an access control list allows others)"
}
root_alone /Library
root_alone /Library/LaunchDaemons
mkdir -p /Library/PrivilegedHelperTools
root_alone /Library/PrivilegedHelperTools

# Copy into the root-owned folder first, then check the copy: what is checked is exactly what launchd runs.
tmp= rec=
trap 'rm -f "$tmp" "$rec" "$plist.new"' EXIT
tmp=$(mktemp /Library/PrivilegedHelperTools/.msm-front-light-helper.XXXXXX)
rec=$(mktemp /Library/PrivilegedHelperTools/.msm-front-light-helper.sha256.XXXXXX)
cat "$src" > "$tmp"
got=$(shasum -a 256 "$tmp" | awk '{print $1}')
[ "$got" = "$want" ] || fail "the helper changed after it was built (sha256 $got)"
chown root:wheel "$tmp"
chmod 0755 "$tmp"
codesign --verify --strict "$tmp" 2>/dev/null || fail "the helper has no valid signature (the linker signs it)"
printf '%s  msm-front-light-helper\n%s  sources.sha256\n' "$got" "$sources" > "$rec"
chown root:wheel "$rec"
chmod 0644 "$rec"

cat > "$plist.new" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>$label</string>
	<key>ProgramArguments</key>
	<array>
		<string>$bin</string>
		<string>--allow-uid</string>
		<string>$uid</string>
	</array>
	<key>Sockets</key>
	<dict>
		<key>Listener</key>
		<dict>
			<key>SockPathName</key>
			<string>$sock</string>
			<key>SockPathOwner</key>
			<integer>$uid</integer>
			<key>SockPathGroup</key>
			<integer>0</integer>
			<key>SockPathMode</key>
			<integer>384</integer>
		</dict>
	</dict>
	<key>ProcessType</key>
	<string>Background</string>
</dict>
</plist>
EOF
plutil -lint "$plist.new" >/dev/null
chown root:wheel "$plist.new"
chmod 0644 "$plist.new"

for path in "$bin" "$record" "$plist"; do
  [ ! -d "$path" ] || fail "$path is a folder; remove it first"
done
launchctl bootout "system/$label" 2>/dev/null || true
mv -f "$tmp" "$bin"
mv -f "$rec" "$record"
mv -f "$plist.new" "$plist"
launchctl bootstrap system "$plist"
echo "installed $label for uid $uid (sha256 $got)"
