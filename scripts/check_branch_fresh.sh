#!/usr/bin/env bash
# Pre-push guard: fail when origin/main has commits that are not in the
# history of the branch being pushed — i.e. the branch was cut from (or has
# drifted behind) a stale main. This repo is developed from multiple
# machines, so a locally-green branch can still be based on old code.
# See AGENTS.md "Before starting work".
#
# Limitation: this checks HEAD, not the refs actually being pushed (which
# arrive on stdin). Pushing a non-checked-out branch validates the wrong
# ref; acceptable for the single-developer workflow this guards.
set -u

# Seconds to wait for the fetch. An unreachable SSH port can otherwise hold the
# push for minutes.
fetch_timeout=${CHECK_BRANCH_FRESH_TIMEOUT:-20}
if ! [[ "${fetch_timeout}" =~ ^[1-9][0-9]{0,3}$ ]]; then
    echo "check-branch-fresh: ignoring CHECK_BRANCH_FRESH_TIMEOUT='${fetch_timeout}'; using 20" >&2
    fetch_timeout=20
fi

# `timeout` is not on macOS by default, so wait for the fetch here. Its output
# goes to /dev/null: a leftover ssh must not keep the hook's pipes open.
bounded_fetch() {
    git fetch --quiet origin main >/dev/null 2>&1 &
    local pid=$! deadline=$((SECONDS + fetch_timeout))
    while kill -0 "${pid}" 2>/dev/null; do
        if [ "${SECONDS}" -ge "${deadline}" ]; then
            # Let git clean up its lock files, but do not rely on it stopping.
            kill "${pid}" 2>/dev/null
            sleep 1
            kill -KILL "${pid}" 2>/dev/null
            wait "${pid}" 2>/dev/null
            return 1
        fi
        sleep 0.2
    done
    wait "${pid}"
}

# Fail open when offline: a fetch failure must not block pushing.
if ! bounded_fetch; then
    echo "check-branch-fresh: could not fetch origin/main (offline?); skipping check" >&2
    exit 0
fi

behind=$(git rev-list --count HEAD..origin/main)
if [ "${behind}" -gt 0 ]; then
    echo "check-branch-fresh: origin/main has ${behind} commit(s) missing from this branch:" >&2
    git log --oneline HEAD..origin/main | head -10 >&2
    echo "" >&2
    echo "The branch is based on a stale main. Rebase before pushing:" >&2
    echo "    git rebase origin/main" >&2
    echo "Or, if being behind is intentional, skip once with:" >&2
    echo "    SKIP=check-branch-fresh git push" >&2
    exit 1
fi
exit 0
