#!/system/bin/sh
# Own temporary layout provider. No IME, accessibility or system-setting changes.
set -u
serial="$1"; boot="$2"; token="$3"; firmware="${4:-}"
case "$token" in *[!0-9a-f]*|'') exit 64;; esac
[ "${#token}" -eq 32 ] || exit 64
case "$boot" in *[!0-9]*|'') exit 64;; esac
case "$firmware" in *[!A-Za-z0-9._-]*|'') exit 64;; esac
base="/data/local/tmp/pfdm-keyboard-$token"
[ "$(getprop ro.serialno)" = "$serial" ] && [ "$(settings get global boot_count)" = "$boot" ] || exit 65
# The firmware the session latched (190, 191, or one the user accepted); no other gate here.
[ "$(getprop ro.build.display.id)" = "$firmware" ] || exit 65
[ -z "$(pm path pt.pfdm.kcmprobe)" ] || exit 66
main=$$; watch=''; owned=0; cleaned=0
cleanup() {
    [ "$cleaned" -eq 0 ] || return
    cleaned=1
    trap '' HUP TERM INT
    [ -z "$watch" ] || kill "$watch" 2>/dev/null
    rc=0
    [ "$owned" -eq 0 ] || timeout 12 pm uninstall pt.pfdm.kcmprobe || rc=72
    rm -f "$base.sh" "$base.jar" "$base.apk"
    [ -z "$(pm path pt.pfdm.kcmprobe)" ] || rc=74
    echo "KCM_FINAL rc=$rc"
}
trap cleanup EXIT
trap 'exit 124' HUP TERM INT
(sleep 60 & child=$!; trap 'kill "$child" 2>/dev/null; exit 0' TERM HUP INT; wait "$child"; kill -TERM "$main" 2>/dev/null) & watch=$!
owned=1
timeout 15 pm install -r "$base.apk" || exit 67
timeout 8 am broadcast --include-stopped-packages -a android.hardware.input.action.QUERY_KEYBOARD_LAYOUTS -p pt.pfdm.kcmprobe || exit 68
echo "KCM_READY $token"
while IFS= read -r line; do [ "$line" != stop ] || break; done
exit 0
