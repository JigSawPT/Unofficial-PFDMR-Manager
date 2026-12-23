#!/system/bin/sh
# Keep the PFDM presence sensor from sleeping the display only while stdin lives.
# Binder transaction numbers were checked against this exact firmware.
set -u
requested_tracking="${1:-0}"
case "$requested_tracking" in 0|1) ;; *) echo 'PFDM_AWAKE_ERROR invalid_tracking'; exit 1 ;; esac

expected_firmware="${2:-}"
expected_serial="${3:-}"
expected_boot="${4:-}"
accepted_runtime="${5:-}"
case "$expected_serial" in ''|*[!A-Za-z0-9._-]*) echo 'PFDM_AWAKE_ERROR invalid_serial'; exit 1 ;; esac
case "$expected_firmware" in ''|*[!A-Za-z0-9._-]*) echo 'PFDM_AWAKE_ERROR explicit_identity_required'; exit 1 ;; esac
# The VR runtime identity: SHA-256 of the files that define and serve transactions 13/14, or "unread".
runtime_identity() {
    set -- $(sha256sum /system/framework/framework.jar /system/framework/services.jar 2>/dev/null)
    if [ "$#" -eq 4 ] && [ "$2" = /system/framework/framework.jar ] && [ "$4" = /system/framework/services.jar ]; then
        echo "framework.jar:$1,services.jar:$3"
    else
        echo unread
    fi
}
if [ "$expected_firmware" != "D3_4.7.0.190" ] && [ "$expected_firmware" != "D3_4.7.0.191" ]; then
    # Another firmware only with the runtime identity the caller accepted, found again here before any call.
    if [ -z "$accepted_runtime" ] || [ "$(runtime_identity)" != "$accepted_runtime" ]; then
        echo 'PFDM_AWAKE_ERROR runtime_identity_not_accepted'
        exit 1
    fi
fi
case "$expected_boot" in ''|*[!0-9]*) echo 'PFDM_AWAKE_ERROR explicit_boot_required'; exit 1 ;; esac
verify_identity() {
    [ "$(getprop ro.build.display.id)" = "$expected_firmware" ] &&
    [ "$(getprop ro.serialno)" = "$expected_serial" ] &&
    [ "$(settings get global boot_count)" = "$expected_boot" ]
}
if ! verify_identity; then
    echo 'PFDM_AWAKE_ERROR firmware_changed'
    exit 1
fi

# The shell already has its script open. Each caller uploads a fresh copy.
# Unlink only the two installed copies, before changing any headset setting.
case "$0" in
    /data/local/tmp/pfdm-awake-lease-fw190.sh|/data/local/tmp/pfdm-frequency-awake-fw190.sh)
        rm -f "$0" || { echo 'PFDM_AWAKE_ERROR temporary_file_cleanup_failed'; exit 1; }
        ;;
esac

read_sensor() {
    result="$(service call yvr_runtime 14 | tr -s '[:space:]' ' ')"
    case "$result" in
        *'00000000 00000001'*) echo 1 ;;
        *'00000000 00000000'*) echo 0 ;;
        *) echo 'PFDM_AWAKE_ERROR cannot_read_sensor' >&2; return 1 ;;
    esac
}

previous="$(read_sensor)" || exit 1
previous_tracking="$(settings get system vr_tracking_enabled)"
case "$previous_tracking" in
    0|1|null) ;;
    *) echo 'PFDM_AWAKE_ERROR unknown_tracking_state'; exit 1 ;;
esac
restoring=0
sensor_changed=0
tracking_changed=0
ready=0
restore_sensor() {
    trap '' HUP INT TERM
    [ "$restoring" = 0 ] || return 0
    restoring=1
    if [ "$ready" = 0 ] && [ "$sensor_changed" = 0 ] && [ "$tracking_changed" = 0 ]; then
        return 0
    fi
    identity_ok=0
    for attempt in 1 2 3; do
        if verify_identity; then
            identity_ok=1
            break
        fi
        [ "$attempt" -lt 3 ] && sleep 1
    done
    if [ "$identity_ok" != 1 ]; then
        echo 'PFDM_AWAKE_ERROR identity_changed_restore_refused' >&2
        return 1
    fi
    restore_failed=0
    if [ "$tracking_changed" = 1 ]; then
        if [ "$previous_tracking" = null ]; then
            settings delete system vr_tracking_enabled >/dev/null || restore_failed=1
        else
            settings put system vr_tracking_enabled "$previous_tracking" || restore_failed=1
        fi
        restored_tracking="$(settings get system vr_tracking_enabled)"
        if [ "$restored_tracking" != "$previous_tracking" ]; then
            echo 'PFDM_AWAKE_ERROR tracking_restore_failed' >&2
            restore_failed=1
        fi
    else
        restored_tracking="$(settings get system vr_tracking_enabled)"
    fi
    if [ "$sensor_changed" = 1 ]; then
        if [ "$(read_sensor 2>/dev/null || true)" != "$previous" ]; then
            service call yvr_runtime 13 i32 "$previous" >/dev/null
        fi
        restored="$(read_sensor)" || restored=unknown
        if [ "$restored" != "$previous" ]; then
            echo 'PFDM_AWAKE_ERROR sensor_restore_failed' >&2
            restore_failed=1
        fi
    else
        restored="$(read_sensor)" || restored=unknown
    fi
    echo "PFDM_AWAKE_RESTORED sensor=$restored tracking=$restored_tracking"
    return "$restore_failed"
}
trap restore_sensor EXIT
trap 'exit 0' HUP INT TERM
# The PC end of the output may be gone before the input is seen to close: a write to it
# must not kill this shell before the EXIT trap has put things back (the session guard does the same).
trap '' PIPE

if [ "$previous" != 0 ]; then
    sensor_changed=1
fi
service call yvr_runtime 13 i32 0 >/dev/null
if [ "$previous_tracking" != "$requested_tracking" ]; then
    tracking_changed=1
    settings put system vr_tracking_enabled "$requested_tracking"
fi
current_tracking="$(settings get system vr_tracking_enabled)"
current="$(read_sensor)" || exit 1
if [ "$current" != 0 ] || [ "$current_tracking" != "$requested_tracking" ]; then
    echo 'PFDM_AWAKE_ERROR cannot_start_3dof_session'
    exit 1
fi
ready=1
echo "PFDM_AWAKE_READY previous=$previous current=$current tracking_previous=$previous_tracking tracking_current=$current_tracking"

missed_keepalives=0
# ABSENT ("Pause apps if I take the headset off"): the person took the headset off after wearing it.
# The presence sensor works again as without the Manager, so the headset sleeps and pauses apps; KEEPALIVE keeps this
# lease alive without switching the sensor off again. PRESENT (the headset is worn again) goes back to keeping it awake.
absent=0
# A caller writing from Windows in text mode ends each command with a carriage return (adb drops it; a local sh keeps it).
cr="$(printf '\r')"
while true; do
    IFS= read -r -t 5 command
    read_status=$?
    command="${command%"$cr"}"
    case "$read_status" in
        0)
            [ "$command" = RELEASE ] && break
            if [ "$command" = KEEPALIVE ]; then
                missed_keepalives=0
                if [ "$absent" = 0 ]; then
                    service call yvr_runtime 13 i32 0 >/dev/null || exit 1
                fi
            elif [ "$command" = ABSENT ] && [ "$absent" = 0 ]; then
                absent=1
                sensor_changed=1
                service call yvr_runtime 13 i32 1 >/dev/null || exit 1
                echo 'PFDM_AWAKE_ABSENT sensor=1'
            elif [ "$command" = PRESENT ] && [ "$absent" = 1 ]; then
                absent=0
                service call yvr_runtime 13 i32 0 >/dev/null || exit 1
                echo 'PFDM_AWAKE_PRESENT sensor=0'
            fi
            ;;
        142)
            missed_keepalives=$((missed_keepalives + 1))
            if [ "$missed_keepalives" -ge 4 ]; then
                echo 'PFDM_AWAKE_ERROR keepalive_timeout' >&2
                exit 1
            fi
            # Eye/motion callbacks can schedule sleep even with proximity disabled.
            # This also cancels and renews their 60-second timers, without settings.
            if [ "$absent" = 0 ]; then
                service call yvr_runtime 13 i32 0 >/dev/null || exit 1
            fi
            ;;
        1) break ;;
        *) echo "PFDM_AWAKE_ERROR stdin_status=$read_status" >&2; exit 1 ;;
    esac
done
