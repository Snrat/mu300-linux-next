#!/bin/sh
# For people who test the hotspot's auto-sleep and the standby power-off on their own device
# (docs/TEST-U30PRO-STANDBY.zh-CN.md). Copy it to the device and run it there as root:
#   sh standby-test.sh cycle [N]   the hotspot off and on N times (20) the way auto-sleep does it; keep to USB for this
#   sh standby-test.sh start       note from now on when the hotspot falls asleep and comes back, until the next reboot
#   sh standby-test.sh report      the results, to be sent back: no network name, password, address, IMEI or number
#   sh standby-test.sh stop        end the notes; "stop clean" removes the results as well
# It changes no setting. Everything it writes is in /root/standby-test.
set -u
D=${STANDBY_TEST_DIR:-/root/standby-test} R=${STANDBY_TEST_ROOT:-}
FAULTS='set power on fail|firmware does not answer|cmd timed-out|SDIO TX wake failed|BUG:|Oops|WARNING: '

now() { read -r t _ < "$R/proc/uptime"; echo "${t%%.*}"; }
faults() { # the kernel's lines so far, each once, without addresses; its log keeps only the newest
    dmesg | grep -E "$FAULTS" | grep -v ramoops | sed 's/\([0-9A-Fa-f]\{2\}:\)\{5\}[0-9A-Fa-f]\{2\}/xx:xx/g' >> "$D/faults"
    sort -u "$D/faults" > "$D/faults.new" && mv "$D/faults.new" "$D/faults"
}
running() { [ -s "$D/pid" ] && kill -0 "$(cat "$D/pid")" 2>/dev/null; }
note() { echo "$(date +%s) $1" >> "$D/events"; }

case ${1:-} in
cycle|start) mkdir -p "$D"; chmod 700 "$D" ;;
report|stop) [ -d "$D" ] || { echo 'Nothing has been tested yet: run "cycle" or "start" first.' >&2; exit 1; } ;;
esac

case ${1:-} in
cycle)
    n=${2:-20}
    case $n in ''|*[!0-9]*|0*|????*) echo 'usage: standby-test.sh cycle [1-999]' >&2; exit 2 ;; esac
    ap=$(ubus list 'hostapd.*' 2>/dev/null | head -n 1)
    [ -n "$ap" ] || { echo 'The hotspot is not on: switch it on first.' >&2; exit 1; }
    radios=$(uci -q show wireless | sed -n 's/^wireless\.\([A-Za-z0-9_]*\)=wifi-device$/\1/p')
    radios=$(for r in $radios; do [ "$(uci -q get "wireless.$r.disabled")" = 1 ] || echo "$r"; done)
    all() { for r in $radios; do ubus call network.wireless "$1" "{\"device\":\"$r\"}" >/dev/null 2>&1; done; }
    up() { ubus call "$ap" get_status 2>/dev/null | grep -q '"ENABLED"'; }
    # whatever ends this script, the hotspot is on again; a lost connection does not end it
    trap '' HUP PIPE; trap 'all up; exit 1' INT TERM
    i=0 bad=0
    while [ $i -lt "$n" ]; do
        i=$((i+1)); all down
        t=$(now); while ubus list "$ap" >/dev/null 2>&1 && [ $(( $(now)-t )) -lt 20 ]; do sleep 1; done
        sleep 3; t=$(now); all up
        while ! up && [ $(( $(now)-t )) -lt 90 ]; do sleep 1; done
        if up; then s=$(( $(now)-t )) bad=0; else s=failed bad=$((bad+1)); fi
        echo "$(date +%s) $s" >> "$D/cycles"; faults; echo "$i/$n: $s" 2>/dev/null
        [ $bad -lt 3 ] || { echo 'The hotspot failed three times in a row: stopped. Restart the device.' 2>/dev/null; break; }
        sleep 3
    done
    [ $bad = 0 ] || all up ;;
start)
    running && { echo 'Already noting.'; exit 0; }
    ubus list unisoc.wifi-sleep >/dev/null 2>&1 || { echo 'Auto-sleep does not run on this system (it needs the test package).' >&2; exit 1; }
    setsid sh "$0" watch </dev/null >/dev/null 2>&1 &
    sleep 1; running || { echo 'Could not start.' >&2; exit 1; }
    echo 'Noting. Unplug the device now; run "report" afterwards.' ;;
watch)
    echo $$ > "$D/pid"; note start; last=false
    ubus listen unisoc.wifi-sleep | while read -r line; do
        s=$(jsonfilter -s "$line" -e '@["unisoc.wifi-sleep"].sleeping')
        [ "$s" != "$last" ] || continue
        last=$s; case $s in true) note asleep ;; false) note awake ;; esac; faults
    done ;;
report)
    faults
    echo '== MU300 Fusion standby test'
    echo "version $(head -n 1 "$R/etc/mu300/image-version" 2>/dev/null)"
    echo "model $(cat "$R/etc/mu300/model" 2>/dev/null) $(cat "$R/etc/mu300/device-model" 2>/dev/null) kernel $(uname -r)"
    echo "now $(date '+%F %T'), started $(date -d "@$(( $(date +%s)-$(now) ))" '+%F %T')"
    echo "write retry $(dmesg | grep -c 'aicsdio: write retry')"
    echo "auto-sleep $(ubus call unisoc.wifi-sleep get 2>/dev/null | tr -d '\n\t' | grep . || echo 'does not run')"
    [ ! -s "$R/etc/unisoc-standby.json" ] || echo "last power-off $(cat "$R/etc/unisoc-standby.json")"
    [ ! -s "$D/cycles" ] || cut -d' ' -f2 "$D/cycles" | sort -n | awk '
        $1=="failed" {bad++; next} {s[++n]=$1}
        END {printf "off and on: %d good, %d failed", n, bad; if (n) printf "; seconds until it was on: %d / %d / %d (least, middle, most)", s[1], s[int((n+1)/2)], s[n]; print ""}'
    if [ -s "$D/events" ]; then
        echo 'asleep from, minutes, % before and after, mA before and asleep, how it ended:'
        awk -F'[ ,]' -v now="$(date +%s)" '
            FNR==NR {if ($1 ~ /^[0-9]+$/) {t[++n]=$1; p[n]=$2; ma[n]=-$3; st[n]=$6}; next}
            {e[++m]=$1; what[m]=$2}
            function mean(a, b,   i, s, c) {for (i=1; i<=n; i++) if (t[i]>=a && t[i]<=b && st[i]=="D") {s+=ma[i]; c++}; return c ? int(s/c+0.5) : "-"}
            END {
                for (k=1; k<=m; k++) if (what[k]=="asleep") {
                    a=e[k]; b=k<m ? e[k+1] : now; how=k==m ? "still asleep" : what[k+1]=="awake" ? "woken" : "the device was off"
                    first=last="-"; end=b; prev=0
                    for (i=1; i<=n; i++) if (t[i]>=a-60 && t[i]<b) {
                        if (prev && t[i]-prev>300) {end=prev; how="the device was off"; break}
                        if (first=="-") first=p[i]
                        last=p[i]; prev=t[i]
                    }
                    if (how=="the device was off" && prev) end=prev
                    print a, int((end-a)/60+0.5), first "->" last, mean(a-420, a-60), mean(a+120, end-60), how
                }
            }' "$R/etc/mu300/battery/battery.csv" "$D/events" | while read -r a rest; do echo "  $(date -d "@$a" '+%m-%d %H:%M')  $rest"; done
        [ "$(cut -d' ' -f2 "$D/events" | grep -c asleep)" -gt 0 ] || echo '  never'
    fi
    echo "faults in the kernel log: $(grep -c . "$D/faults")"; head -n 10 "$D/faults" | cut -c1-200 ;;
stop)
    ! running || kill -TERM -"$(cat "$D/pid")" 2>/dev/null
    rm -f "$D/pid"
    [ "${2:-}" != clean ] || rm -f "$D/events" "$D/cycles" "$D/faults"
    [ "${2:-}" != clean ] || rmdir "$D"
    echo 'Stopped.' ;;
*) sed -n '4,7s/^#  *//p' "$0"; exit 2 ;;
esac
