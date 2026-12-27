#!/bin/bash
# N07: v210 = v2.1.0, cand = f686c7f (main, 2.2 API locked); then #247.
# START, HOURS and FREEZE must come from the maintainer. With FREEZE=1,
# Chrome's scopes are frozen at window open and thawed on exit, on any signal,
# and by a systemd timer as a backstop.
B=$HOME/.cache/aiogzip-bench-272
M=/home/geoff/Projects/personal/aiogzip
P=$M/.venv/bin/python
LOG=${LOG:-$B/n07.log}; OUT=${OUT:-$B/out-n07}; mkdir -p "$OUT"
: "${START:?}" "${HOURS:?}" "${FREEZE:?}"
CHROME_GLOB=${CHROME_GLOB:-'app-com.google.Chrome-*.scope'}
cd "$M" || exit 2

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
if [ "$FREEZE" = 1 ]; then
    # Backstop: thaw Chrome 10 minutes after the deadline even if this script was killed.
    systemd-run --user --quiet --unit=aiogzip-bench-n07-thaw-$$ --on-calendar="$(date -d @$((deadline+600)) '+%Y-%m-%d %H:%M:%S')" \
        /bin/bash -c "for u in \$(systemctl --user list-units --no-legend --plain '$CHROME_GLOB' | awk '{print \$1}'); do systemctl --user thaw \$u; done" \
        && log "backstop thaw timer set for $(date -d @$((deadline+600)) +%T)" || log "backstop timer NOT set"
fi
while [ "$(date +%s)" -lt "$start_at" ]; do sleep 60; done
log "window open; deadline $(date -d @$deadline)"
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

ROUNDS=${ROUNDS:-10}; SECS=${SECS:-1}; SUITE_ROUNDS=${SUITE_ROUNDS:-8}
setengine() { if [ "$1" = stdlib ]; then export AIOGZIP_ENGINE=stdlib; else unset AIOGZIP_ENGINE; fi; }
orders=("v210 cand" "cand v210")
for round in $(seq 1 "$ROUNDS"); do
    for engine in zlib-ng stdlib; do
        for src in ${orders[$(( (round-1) % 2 ))]}; do
            quiet || { log "deadline; not finished"; exit 3; }
            setengine "$engine"; name="micro-$src-$engine-r$round"
            log "$name (load $(cut -d' ' -f1-3 /proc/loadavg))"
            PYTHONPATH="$B/$src/src" taskset -c 8 "$P" "$B/micro272.py" "$SECS" > "$OUT/$name.json" 2> "$OUT/$name.err" || log "FAILED $name"
        done
    done
done
unset AIOGZIP_ENGINE
pair=("v210 cand" "cand v210")
for round in $(seq 1 "$SUITE_ROUNDS"); do
    for engine in zlib-ng stdlib; do
        for src in ${pair[$(( (round-1) % 2 ))]}; do
            quiet || { log "deadline; not finished"; exit 3; }
            name="suite-$src-$engine-r$round"
            log "$name (load $(cut -d' ' -f1-3 /proc/loadavg))"
            "$P" "$B/cand/benchmarks/run_benchmarks.py" --category io,micro --source-root "$B/$src" --engine "$engine" --output "$OUT/$name.json" > "$OUT/$name.log" 2>&1 || log "FAILED $name"
        done
    done
done
vs=(a1:plain cand:plain cand:batch cand:noyield cand:both)
for round in $(seq 1 8); do
    for k in 0 1 2 3 4; do
        v=${vs[$(( (k+round) % 5 ))]}; src=${v%%:*}; var=${v##*:}
        quiet || { log "deadline; not finished"; exit 3; }
        name="m247-$src-$var-r$round"; log "$name"
        PYTHONPATH="$B/$src/src" taskset -c 8 "$P" "$B/micro247.py" "$var" > "$OUT/$name.json" 2> "$OUT/$name.err" || log "FAILED $name"
    done
done
log "finished"
