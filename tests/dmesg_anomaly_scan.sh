#!/bin/sh
# Kernel log anomaly scan for kernel acceptance rounds (docs/KERNEL-PREEMPT-LAZY.zh-CN.md). Read-only, no tracer.
#   dmesg_anomaly_scan.sh [LOG]                  count the anomaly signatures in the kernel log (dmesg) or in LOG
#   dmesg_anomaly_scan.sh --against BASE [LOG]   the same, then compare with BASE, an earlier output of this script
#                                                (the R2 baseline): print NEW / KNOWN / GONE lines, exit 1 on any NEW
# A signature is the kind of problem and what it names (task, module, file:line, device), without timestamps, PIDs
# or worker numbers, so two boots of one kernel give the same lines and a new kernel's new problems stand out.
# Kinds: panic oops bug sched-while-atomic sleep-in-atomic preempt-unsafe soft-lockup hard-lockup rcu-stall
# module-vermagic module-symbol-version module-unknown-symbol module-insert-failed warning hung-task probe-failed
# oom-kill segfault (user-space crashes, arm64's "unhandled ... fault" included) call-trace. R2 already logs some of them (hung-task for vendor threads that sleep for good, see the kernel
# config fragment), which is why acceptance compares against the baseline instead of expecting none.
# Output: "# kernel ..." then "COUNT<TAB>SIGNATURE" lines sorted by signature. POSIX sh and awk (BusyBox too).
set -u
against=
if [ "${1:-}" = --against ]; then
    [ -n "${2:-}" ] && [ -r "$2" ] || { echo "usage: $0 [--against BASE] [LOG]" >&2; exit 2; }
    against=$2
    shift 2
fi
[ $# -le 1 ] || { echo "usage: $0 [--against BASE] [LOG]" >&2; exit 2; }

scan() {
    awk '
    function name(s) { gsub(/[0-9]+/, "N", s); return s }
    function add(sig) { count[sig]++ }
    {
        line = $0
        sub(/^<[0-9]+>/, "", line)
        sub(/^\[ *[0-9]+\.[0-9]+\] /, "", line)
        sub(/^\[ *T[0-9]+\] /, "", line)
        if (line ~ /Kernel panic - not syncing/) { add("panic"); next }
        if (line ~ /Internal error: Oops/ || line ~ /Unable to handle kernel/) { add("oops"); next }
        if (match(line, /BUG: scheduling while atomic: .*$/)) {
            s = substr(line, RSTART + 30); sub(/\/[0-9]+\/0x[0-9a-fA-F]+.*$/, "", s)
            add("sched-while-atomic " name(s)); next
        }
        if (match(line, /BUG: sleeping function called from invalid context at [^ ]+/)) {
            s = substr(line, RSTART, RLENGTH); sub(/^.* at /, "", s); add("sleep-in-atomic " s); next
        }
        if (match(line, /BUG: using [^ ]+ in preemptible .* code: .*$/)) {
            s = substr(line, RSTART, RLENGTH); sub(/^.* code: /, "", s); sub(/\/[0-9]+$/, "", s)
            f = line; sub(/^.*BUG: using /, "", f); sub(/ in preemptible.*$/, "", f)
            add("preempt-unsafe " f " " name(s)); next
        }
        if (line ~ /BUG: soft lockup/) {
            s = line; sub(/^.*\[/, "", s); sub(/:[0-9]+\].*$/, "", s); add("soft-lockup " name(s)); next
        }
        if (line ~ /[Hh]ard LOCKUP/) { add("hard-lockup"); next }
        if (line ~ /detected stalls? on/ || line ~ /self-detected stall on/ || line ~ /kthread starved for/) {
            add("rcu-stall"); next
        }
        if (match(line, /BUG: [^:]+/)) {
            s = substr(line, RSTART + 5, RLENGTH - 5); add("bug " name(s)); next
        }
        if (line ~ /: version magic .* should be /) {
            s = line; sub(/: version magic .*$/, "", s); sub(/^.* /, "", s); add("module-vermagic " s); next
        }
        if (line ~ /: disagrees about version of symbol /) {
            s = line; sub(/: disagrees about version.*$/, "", s); sub(/^.* /, "", s); add("module-symbol-version " s); next
        }
        if (line ~ /: Unknown symbol /) {
            s = line; sub(/: Unknown symbol.*$/, "", s); sub(/^.* /, "", s); add("module-unknown-symbol " s); next
        }
        if (line ~ /kmodloader: failed to insert /) {
            s = line; sub(/^.*failed to insert /, "", s); sub(/^.*\//, "", s); sub(/[ \t].*$/, "", s)
            add("module-insert-failed " s); next
        }
        if (match(line, /WARNING: CPU: [0-9]+ PID: [0-9]+ at [^ ]+/)) {
            s = substr(line, RSTART, RLENGTH); sub(/^.* at /, "", s); add("warning " s); next
        }
        if (match(line, /WARNING: at [^ ]+/)) {
            s = substr(line, RSTART + 12, RLENGTH - 12); add("warning " s); next
        }
        if (match(line, /INFO: task .*:[0-9]+ blocked for more than/)) {
            s = substr(line, RSTART + 11); sub(/:[0-9]+ blocked for more than.*$/, "", s); add("hung-task " name(s)); next
        }
        if (line ~ /probe with driver .* failed with error/) {
            d = line; sub(/: probe with driver .*$/, "", d); sub(/^.* /, "", d)
            v = line; sub(/^.*probe with driver /, "", v); sub(/ failed with error.*$/, "", v)
            e = line; sub(/^.*failed with error /, "", e); sub(/[^-0-9].*$/, "", e)
            add("probe-failed " v " " d " " e); next
        }
        if (line ~ /probe of .* failed with error/) {
            d = line; sub(/^.*probe of /, "", d); sub(/ failed with error.*$/, "", d)
            e = line; sub(/^.*failed with error /, "", e); sub(/[^-0-9].*$/, "", e)
            add("probe-failed " d " " e); next
        }
        if (match(line, /Out of memory: Killed process [0-9]+ \([^)]*\)/)) {
            s = substr(line, RSTART, RLENGTH); sub(/^.*\(/, "", s); sub(/\)$/, "", s); add("oom-kill " name(s)); next
        }
        if (line ~ /\[[0-9]+\]: segfault at / || line ~ /\[[0-9]+\]: unhandled .* at 0x/) {
            s = line; sub(/\[[0-9]+\]: (segfault|unhandled) .*$/, "", s); sub(/^.* /, "", s); add("segfault " name(s)); next
        }
        if (line ~ /Call trace:/) { add("call-trace"); next }
    }
    END { for (sig in count) printf "%d\t%s\n", count[sig], sig }
    ' | LC_ALL=C sort -t "$(printf '\t')" -k2
}

out=$(mktemp "${TMPDIR:-/tmp}/dmesg-scan.XXXXXX") || exit 2
trap 'rm -f "$out" "$out.base" "$out.new"' EXIT
if [ $# -eq 1 ]; then
    [ -r "$1" ] || { echo "cannot read $1" >&2; exit 2; }
    printf '# source %s\n' "$1" > "$out"
    scan < "$1" >> "$out" || exit 2
else
    printf '# kernel %s %s\n' "$(uname -r)" "$(uname -v)" > "$out"
    dmesg | scan >> "$out" || exit 2
fi
cat "$out"
[ -n "$against" ] || exit 0

# signatures only: counts depend on uptime and activity, a signature appearing or going away does not
status=0
tab=$(printf '\t')
signatures() { grep -v '^#' "$1" | cut -f2- | LC_ALL=C sort -u; }
signatures "$against" > "$out.base"
signatures "$out" > "$out.new"
while IFS= read -r sig; do
    if grep -Fqx -- "$sig" "$out.base"; then echo "KNOWN${tab}$sig"; else echo "NEW${tab}$sig"; status=1; fi
done < "$out.new"
while IFS= read -r sig; do
    grep -Fqx -- "$sig" "$out.new" || echo "GONE${tab}$sig"
done < "$out.base"
exit $status
