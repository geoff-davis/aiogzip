# 2.2.0 release plan

> **Status:** active. Drafted and approved on 2026-12-21, when the maintainer
> decided D1 to D5 (§2). N10 (#272) and #273 were added on 2026-12-23, after
> a package review. `main` has been `2.2.0.dev0` since 2.1.0 was
> published on 2026-12-20.
>
> **Theme:** handle polish and safer handling of untrusted input. Like 2.1,
> 2.2 adds public names and parameters and changes none.
>
> **Source:** gates M07 and M08 of the [2.1.0 plan](RELEASE_2_1_0_PLAN.md),
> which moved here on 2026-12-09, and the post-2.0 backlog order in #215.
> Each gate names its GitHub issue and does not repeat the issue's
> implementation notes. The GitHub milestone `2.2.0` mirrors §3.

## 1. Baselines and rules

```text
public API baseline:       v2.1.0 (frozen manifest tests/data/public_api_2_1.json)
runtime baseline:          v2.1.0
approved behavior fixes:   exception ledger, BC1–BC37 as of 2026-12-21;
                           2.2 entries start at BC38
file-state model:          plans/design/v2.0.0b2-file-state-model.md
performance baseline:      plans/benchmarks/v2.1.0-m11-performance-check.md
```

Rules (carried over from the 2.1.0 plan):

- **Additive only.** `docs/stability.md` allows a minor release to add
  public names and parameters. Every signature, default, overload,
  exception type and dataclass shape in the 2.1 manifest stays as it is. A
  gate that finds it needs to change one stops and is recorded in §2 as a
  decision.
- **One gzip state machine.** Nothing here adds framing, a member loop or
  its own offload policy outside `codec.py`.
- **Behavior and state changes are recorded.** A change to a documented
  transition needs a file-state model update, and a change to observable
  behavior needs a ledger row, in the same PR. N02 and N10 need both; N03
  needs a ledger row.
- **Hot paths are measured.** A PR that touches the read, readline or
  iteration paths in `_binary.py` or `_text.py` carries an interleaved
  before/after comparison against the performance baseline, following the
  protocol in `AGENTS.md`. Timing runs need a quiet window that the
  maintainer names.
- **One PR per concern,** with both engines' suites and the hosted matrix
  green, and the review D5 names before merge.
- **The maintainer's explicit sign-off closes each gate.** Local tests do
  not establish that a gate is complete.

## 2. Maintainer decisions

Decided by the maintainer on 2026-12-21; D1 was extended, and D6 and D7 added,
on 2026-12-23.

| ID | Decision | Outcome |
| --- | --- | --- |
| D1 | Scope | Required: N02 to N04 (#203, #204, #230) and, since 2026-12-23, N10 (#272). Stretch: N05 (#213, #247), each dropped to a later release without a replan if it is not merged when N06 starts. #211 and the rest of #215's "after 2.1" list stay deferred (§6). |
| D2 | Pre-release | One `2.2.0rc1` with a one-week feedback window before `2.2.0`. The new names freeze at 2.2.0, and N03 can break test suites that run with warnings as errors. |
| D3 | When the `ResourceWarning` (#204) fires | Always, for a handle that was opened and not closed. Python hides `ResourceWarning` by default, so only `-X dev`, `-W` or a test runner shows it, as with CPython's own unclosed-file warning. No opt-in switch. |
| D4 | CLI limits (#230) | Both `--max-decompressed-size` and `--max-members` on `inspect` and `verify`, in one PR. |
| D5 | Review process | As in 2.1: Codex review of each `src/` PR and a cross review of the release candidate. Docs-only and CI-only PRs need the hosted matrix alone. |
| D6 | What a cancelled absolute text `seek()` leaves behind (N10) | The reader stays unusable until `seek(0)`, as BC11 already has it for a source that suspends. A source that cannot rewind has to be reopened. Undoing a half-finished text seek is a riskier change than the case deserves. Other reads cancelled at the new checkpoint stay usable. |
| D7 | Data that is already decoded (N10) | Consuming it does not yield, and N10 does not cover it. A change there touches the fastest line paths; #282 tracks it. |

The 2.1.0 plan's D6 still holds: `mode` is the normalized mode string, such
as `"rb"` or `"wt"`, which the `repr()` already shows.

## 3. Gates

| Gate | Item | Issue |
| --- | --- | --- |
| N01 | This plan and its decisions | |
| N02 | `await open()`, `aclose()`, `mode` | #203 |
| N03 | `ResourceWarning` for an unclosed handle | #204 |
| N04 | CLI size and member limits | #230 |
| N05 | Stretch: duplication and dead code; zlib-ng `read(-1)` regression | #213, #247 |
| N10 | File reads yield to the event loop | #272 |
| N06 | 2.2 API contract | |
| N07 | Performance check | |
| N08 | Candidate, review and feedback | |
| N09 | Publication | |

- [x] N01
- [x] N02
- [x] N03
- [x] N04
- [x] N05 (stretch)
- [x] N10
- [x] N06
- [x] N07
- [ ] N08
- [ ] N09

Where each gate closed:

- N01: D1 to D5 decided on 2026-12-21.
- N02: #203, merged as #280.
- N03: #204, merged as #281.
- N04: #230, merged as #277.
- N10: #272, merged as #283 on 2026-12-25 after the comparison on both
  engines, which its description records: at most 3.3% slower, on in-memory
  reads of incompressible data.
- N05: the 2.2 part of #213, merged as #285 and #286; the rest of #213 stays
  open for a later release. #247 closed on 2026-12-27 as an accepted cost.
- N06: merged as #287 on 2026-12-26. A public name added or renamed after
  this reopens the gate.
- N07: the [performance check](benchmarks/v2.2.0-n07-performance-check.md) of
  2026-12-27. The maintainer accepted the one confirmed cost above 5%: 0.4 µs
  to open and close a tiny in-memory file.

### Order

```text
N01 ─┬─ N02 ─┐
     ├─ N03 ─┼─ N06 ─ N07 ─ N08 ─ N09
     ├─ N04 ─┤
     ├─ N10 ─┤
     └─ N05 (stretch) ┘
```

N02 to N05 and N10 are independent. N10 was added after the numbering was
set, and comes before N06. N02, N03 and N10 all touch the handle classes, so
each rebases on whichever merged before it. N06 starts when the required gates
are merged.

## 4. Gate details

### N02: handle parity

Acceptance:

- `await aiogzip.open(...)` opens and returns the handle, and
  `async with await aiogzip.open(...)` works. `open()` on an open handle
  still raises; only `__aenter__` accepts an already-open handle.
- `aclose()` behaves as `close()`, so `contextlib.aclosing()` works. `mode`
  has the value D6 of the 2.1.0 plan sets, on both handle classes.
- The file-state model's lifecycle table and a ledger row record the
  `__aenter__` relaxation, and the stateful harness covers entering an open
  handle.
- Positive typing cases for mypy and ty.

### N03: ResourceWarning

Acceptance:

- A handle that was opened and dropped without `close()` emits one
  `ResourceWarning` naming the user-facing class, the file and the mode. A
  writer's message says the output is incomplete.
- The finalizer changes no state and performs no I/O.
- No warning after `close()`, after a failed `open()`, or for a handle
  that was never opened.
- aiogzip's own suite passes with `-W error::ResourceWarning`.
- A ledger row records the new warning, and the changelog warns users who
  run their tests with warnings as errors.

### N04: CLI limits

Acceptance:

- `python -m aiogzip inspect` and `verify` take `--max-decompressed-size`
  and `--max-members`, passed to `inspect()` and `verify()`. Both default
  to no limit, as the library does.
- Exceeding a limit exits non-zero with the library's message, without a
  traceback.
- The CLI section of the docs and the untrusted-input recipe in
  `SECURITY.md` show both flags.

### N05: stretch

- **#213, in 2.2:** the dead code, and the cleanup helper on the paths that
  still write its rule out by hand. `_engine._normalized_retained` stays: it
  protects member data if an engine ever reports leftover input differently.
- **#213, after 2.2:** the module moves, which fit best with #211, and the
  hot-path duplicates, each of which needs its own comparison.
- **#247:** find what costs the 0.1 ms on a compressible 8 MiB `read(-1)`
  on zlib-ng. Fix it if the fix is local and measured; otherwise record the
  cause and the decision on the issue and close it.

### N10: file reads yield

A read from a source that never suspends gives other tasks no turn and cannot
be cancelled or timed out until it finishes. #272 has the measurements and the
cause.

Acceptance:

- Sibling tasks make progress, and a timeout is delivered, during binary and
  text reads, `seek()`, `readlines()` and rewind-cache replay from such a
  source. Tests cover each.
- Cancellation at a new checkpoint loses no input and leaves the reader
  usable, except in an absolute text `seek()` (D6).
- A ledger row and a file-state model update record the change.
- The before/after comparison §1 requires, on both engines, in a quiet window.

### N06: API contract

Acceptance:

- `tests/data/public_api_2_2.json` is captured and checked in CI, with a
  test that it contains every 2.1 entry unaltered. `public_api_2_1.json`
  stays unchanged.
- `__all__`, `tests/test_public_exports.py` and the typing contract tests
  for mypy and ty cover every new name and attribute.
- `docs/stability.md` says the 2.2 additions are covered from 2.2.0.
- The release artifact builder and the installed-artifact checks use the
  2.2 manifest.

After this gate no public name is added or renamed without reopening it.

### N07: performance check

Acceptance:

- Interleaved `io,micro` captures of the candidate against v2.1.0, on both
  engines, compared by per-benchmark minimum.
- No benchmark is more than about 5% slower, or each one that is has a
  targeted micro-test and a recorded decision. N03's finalizer is the most
  likely cost, on open and close of short-lived handles.

Needs a quiet window.

### N08: candidate, review and feedback

Acceptance:

- The changelog entry lists every addition and every ledger row.
- A cross review of the exact candidate, as D5 sets, with the required
  hosted checks green at that commit.
- `2.2.0rc1` published, the one-week window passed, and the reports
  received and their dispositions recorded.
- The maintainer's explicit approval.

### N09: publication

Acceptance:

- Release preparation and tagging through the existing release workflow,
  with the recorded artifact hashes.
- The PyPI publish and the GitHub release are both confirmed.
- The docs deploy a `2.2` version and `latest` follows it.
- `main` moves to the next development version, and the plans index marks
  this plan complete.

## 5. Alongside this plan

These add no public API and gate nothing here.

| Issue | Item | Constraint |
| --- | --- | --- |
| #209 | Coverage-guided fuzzing of `GzipDecoder` and the header parser | A scheduled job, never a required check. |
| #210 | Free-threaded 3.14t CI leg and a written support position | Informational until it has been green for a while. |
| #160 | Python 3.15 leg through setup-python | Once setup-python offers 3.15.0. A matrix change must update the branch-protection contexts. |
| #239 | Queued macOS job cancelled without starting | Closed by #274, which reruns such a job. Reopen it if the first real case is not rerun. |
| #273 | Four small fixes from the December 2026 review | Separate PRs, or with a gate that touches the same code. The `flush()` item needs a ledger row if it raises. |

## 6. Deferred past 2.2.0

- **Internal native-file layer** (#211), and AnyIO/Trio (#71) after it.
- **Member-chunked writing and a member index** (#207), then **parallel
  compression** (#208). Both need a file-state model revision.
- **In-memory seek checkpoints** (#72): decide once #207 exists.
- **Tightening the `open()` fallback overload,** so a misspelled keyword
  fails type checking. The freeze covers overload behavior, so this needs
  its own decision.
- **CLI:** several paths and an `info` subcommand; not yet filed.
- **ISA-L:** `docs/adr-isal.md` stands.
- **Yielding while a large decoded buffer is consumed** (#282), by D7.
- **The module moves and hot-path duplicates of #213,** by the N05 split.

## 7. Risks

- **N03 breaks downstream suites that run with `-W error`.** D2's release
  candidate and the changelog call-out are the mitigation; the warning only
  fires for a handle that really leaked.
- **A finalizer runs at an awkward time** (interpreter shutdown, a closed
  loop, a partly constructed object). N03 requires that it touch no state
  and do no I/O, and tests cover construction failure and a failed `open()`.
- **N02's `__aenter__` relaxation hides a double-open bug.** Only entering
  an open handle is allowed; `open()` twice still raises, and the stateful
  harness covers both.
- **N10 slows reads or changes what cancellation leaves behind.** It adds a
  check to the hot read path. The comparison and the cancellation tests are
  part of the gate.
- **No quiet window.** N07 and N10 each wait for one; the other feature gates
  do not.
