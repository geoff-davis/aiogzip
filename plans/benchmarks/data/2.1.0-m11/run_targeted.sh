#!/bin/bash
# M11 targeted test (compressible-peak rows on zlib-ng), window the maintainer
# named on 2026-12-13: one hour from arming, two hours long. Only the runs listed here are in scope.
#   main = 853b19e (2.1 candidate), v202 = v2.0.2 (M02 baseline), v203 = v2.0.3
# Runner: benchmarks/run_benchmarks.py from the clean main worktree (853b19e),
# the main checkout's venv for every source.
# Chrome's systemd scopes are frozen only if $B/freeze-ok exists when the window
# opens (the maintainer approves freezing per window). They are thawed on exit,
# on any signal, and by a separate systemd timer as a backstop.
B=$HOME/.cache/aiogzip-bench-m11
M=/home/geoff/Projects/personal/aiogzip
P=$M/.venv/bin/python
LOG=${LOG:-$B/targeted.log}; OUT=${OUT:-$B/out}; mkdir -p "$OUT"
START=${START:-"2026-12-13 06:09"}
HOURS=${HOURS:-2}
FREEZE=0
CHROME_GLOB=${CHROME_GLOB:-'app-com.google.Chrome-*.scope'}
cd "$B" || exit 2

log() { echo "$(date +%T) $*" >> "$LOG"; }

running_chrome() {
    systemctl --user list-units --no-legend --plain --state=running "$CHROME_GLOB" | awk '{print $1}'
}
freeze_chrome() {
    [ "$FREEZE" = 1 ] || return 0
    for u in $(running_chrome); do
        state=$(systemctl --user show -p FreezerState --value "$u")
        [ "$state" = frozen ] && continue
        if systemctl --user freeze "$u" 2>>"$LOG"; then log "froze $u"; else log "could not freeze $u"; fi
    done
}
thaw_chrome() {
    [ "$FREEZE" = 1 ] || return 0
    for u in $(running_chrome); do
        state=$(systemctl --user show -p FreezerState --value "$u")
        [ "$state" = running ] && continue
        if systemctl --user thaw "$u" 2>>"$LOG"; then log "thawed $u"; else log "could not thaw $u"; fi
    done
}
on_exit() { thaw_chrome; log "exit"; }
trap on_exit EXIT
trap 'log "signal"; exit 4' INT TERM HUP

start_at=$(date -d "$START" +%s)
deadline=$(( start_at + HOURS*3600 ))
echo "armed $(date); window $(date -d @$start_at) to $(date -d @$deadline); runner $(git rev-parse --short HEAD); freeze=$FREEZE" > "$LOG"
while [ "$(date +%s)" -lt "$start_at" ]; do sleep 60; done
log "window open; deadline $(date -d @$deadline)"
if [ -e "$B/freeze-ok" ]; then FREEZE=1; log "freeze-ok present; freezing Chrome"; else log "no freeze-ok; Chrome left running"; fi
if [ "$FREEZE" = 1 ]; then
    # Backstop: thaw Chrome 10 minutes after the deadline even if this script was killed.
    systemd-run --user --quiet --unit=aiogzip-bench-m11t-thaw-$$ --on-calendar="$(date -d @$((deadline+600)) '+%Y-%m-%d %H:%M:%S')" \
        /bin/bash -c "for u in \$(systemctl --user list-units --no-legend --plain '$CHROME_GLOB' | awk '{print \$1}'); do systemctl --user thaw \$u; done" \
        && log "backstop thaw timer set for $(date -d @$((deadline+600)) +%T)" || log "backstop timer NOT set"
fi
freeze_chrome

busy_cores() {
    read -r _ u1 n1 s1 i1 w1 q1 sq1 st1 _ < /proc/stat; sleep 5
    read -r _ u2 n2 s2 i2 w2 q2 sq2 st2 _ < /proc/stat
    awk -v b=$(( (u2+n2+s2+q2+sq2+st2)-(u1+n1+s1+q1+sq1+st1) )) -v t=$(( (u2+n2+s2+i2+w2+q2+sq2+st2)-(u1+n1+s1+i1+w1+q1+sq1+st1) )) -v c=$(nproc) 'BEGIN{printf "%.2f", b/t*c}'
}
top_procs() {
    top -b -n 2 -d 2 -w 200 | awk '/^top -/{n++} n==2 && $1 ~ /^[0-9]+$/ {print}' | head -5 | awk '{printf "    %s%% %s (pid %s)\n", $9, $12, $1}'
}
quiet() {
    while :; do
        [ "$(date +%s)" -ge "$deadline" ] && return 1
        freeze_chrome
        b=$(busy_cores)
        if awk -v b="$b" -v g="${GATE:-0.5}" 'BEGIN{exit !(b < g)}'; then return 0; fi
        log "busy=$b cores, load $(cut -d' ' -f1-3 /proc/loadavg), waiting; top:"
        top_procs >> "$LOG"
        sleep 30
    done
}

ROUNDS=${ROUNDS:-8}
variants=("main 0" "v203 0" "main 1" "v203 1")
RES=$B/targeted.jsonl; : > "$RES"
"$P" -c "import gzip; open('$B/compressible.gz', 'wb').write(gzip.compress(b'A' * 8 * 1024 * 1024, mtime=0))" || { log "could not write compressible.gz"; exit 2; }
for round in $(seq 1 "$ROUNDS"); do
    for i in 0 1 2 3; do
        set -- ${variants[$(( (i + round - 1) % 4 ))]}
        src=$1; prelude=$2
        quiet || { log "deadline; not finished"; exit 3; }
        log "r$round $src prelude=$prelude (load $(cut -d' ' -f1-3 /proc/loadavg))"
        PYTHONPATH="$B/$src/src" "$P" "$B/targeted.py" "$prelude" 5 "$B/compressible.gz" >> "$RES" 2>>"$LOG" || log "FAILED r$round $src $prelude"
    done
done
log "finished"
