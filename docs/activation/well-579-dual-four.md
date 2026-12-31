# WELL-579: coordinated dual-four verification (private source candidate)

This proposed DevCore 1.5.2 successor engine is not an installation, activation, or
qualification of simultaneous NewYou verification. It requires the separately
reviewed NewYou consumer's generation-bound two-lane lease, atomic migration
barrier, and bounded whole-operation application scope. Existing T3 runs and
the installed executable must not be changed while they hold old authority.

## Interface

The supported consumer invokes exactly one of:

- `verify --adapter <tracked-executable> --dual-lane dot --lane-lease <32hex> --workers 2|4 ...`
- `verify --adapter <tracked-executable> --dual-lane shared --lane-lease <32hex> --workers 2|4 ...`

Four is an upper limit; the allocator may select exactly two before work starts
if aggregate pressure or the fixed ordered port prefix cannot support four.
It never starts one, changes lanes or pools, retries after runtime failure, or
treats a deferred admission as successful verification. The caller owns its
explicit mode and the scope's complete lifetime; raw standalone invocation,
copied legacy executables, caller-supplied database endpoints, and uncoordinated
legacy access concurrent with these lanes are outside this contract.

Before any heavy candidate preparation, the upgraded consumer must atomically
reserve the lane's requested application envelope (and anticipated database
budget) under the original common lease's physical inode. This is a requirement
for consumer adoption: upstream engine reservation alone does not protect work
done before the engine is launched or after its terminal engine record. The
consumer must retain its charge until preparation, application and owned process
drain are independently complete. The engine then also uses its existing
canonical short admission mutex and registry, never an alternate registry.

| Lane | Fixed ordered disposable PostgreSQL pool |
| --- | --- |
| Dot | 55800–55803 |
| T3/shared | 55810–55813 |

Legacy 55434–55437 and exact-eight 55680–55687 are not dual pools. Dot persistent
DEV/TEST 55820/55821, the existing protected ports, and all provider/campaign
endpoints are excluded. Each canonical allocation is a unique identity bound
to a single loopback-only Docker ID and generation.

The consumer places the complete scoped application operation in
`newyou-dual-{lane}-{lease}.scope`, an actual cgroup-v2 user scope. Its requested
two-worker profile has 4 GiB memory maximum / 3.5 GiB high and 4 CPU equivalents;
the four-worker request has 5.5 GiB maximum / 5 GiB high and 8 CPU equivalents.
Both forbid the scope's own swap. Each admitted PostgreSQL container receives
a 512 MiB memory/no swap hard envelope and 0.4 CPU equivalents. The engine
checks these actual limits rather than accepting a metadata claim, and binds
the scope's actual owner, name, inode and device. Before database credentials or application tasks, the engine also verifies each actual running Docker PID, exact Docker identity/name/labels, its unique full-ID cgroup root, the kernel memory/swap/CPU caps and zero OOM; bounded runtime observations recheck the same scope and OOM state. Each BEAM worker uses two
schedulers.

The aggregate admission model reserves 8 GiB host headroom, 4 host CPU
equivalents, the full requested application caps and admitted actual database
caps. Approximate aggregate minimums: 2+2 explicitly requested = 18 GiB and
13.6 CPUs; 4+4 = 23 GiB and 23.2 CPUs, rounded up for integer host CPU capacity.
A four-worker request admitted at two retains the larger application budget.
Only resident anonymous memory observed in the same exact disjoint application
scopes at both ends of the sample may be credited back against remaining
headroom. No guessed PostgreSQL/page-cache credit, overlapping scope, stale
affinity, or arbitrary environment claim is accepted. The host reserve remains
an uncredited hard floor. Initial observation spans a complete bounded
25-sample, 120-second cadence (4.5–6 seconds between samples, 119.9–125
seconds total); reservation, pre-execution, post-describe and pre-database
checks read actual pressure and aggregate capacity.

WELL-586 qualifies a dual-only paging exception, not a new allocation or
runtime limit. The compatible active consumer lane record schema 2 carries a
mandatory authenticated, page-aligned `swap_witness` bound to its exact
existing owner/lease/source and live lock/launch. The engine retains it as
`consumer_swap_witness` in the exact generation and never starts a new
counter origin. Both endpoints of actual host samples are retained, including
monotonic lower/upper bounds immediately around each actual host counter
read, uncredited effective available memory and pressure. Positive interval
and gap limits use the conservative time bounds, not a whole-frame endpoint
that could hide a delayed counter read. Rejected sampled admission polls
and the first actual execution baseline retain their sanitized exact point
and prior witness rather than accepting or silently retrying an incomplete
observation.
For the entire prelaunch chain (outer work, complete engine window, fresh
atomic admission and first execution baseline), a positive global change
requires every relevant endpoint healthy, at least 15 GiB uncredited
effective headroom, and cumulative bytes at most the smaller of 48 MiB and
0.2% of the minimum observed effective available memory. The zero-paging
route remains available when existing capacity is otherwise sufficient.
The existing hard memory/CPU/disk/pressure floors, no anonymous-credit
substitution for high headroom, per-scope no-swap and OOM checks remain.

No backwards counter/clock, positive unknown gap, or three consecutive
actual positive bounded intervals are allowed before work. A forced phase
point cannot silently reset a real interval. Isolated measured background
paging at a fresh, healthy phase point may be counted rather than treated
as failure solely because its global counter changed. Once controlled
preparation starts, a quiet lower-headroom observation does not retroactively
invalidate earlier qualified paging; no new setup paging is accepted outside
both healthy high-headroom endpoints or across an unobserved positive gap.
The engine retains the original origin through setup and the existing strict
cumulative runtime limit of less than 64 MiB; no separate runtime allowance
is granted. Existing sustained runtime pressure, early swap exception, hard
8 GiB uncredited reserve, application and PostgreSQL cgroup/OOM/identity
guards remain. No global page-out is attributed to a particular workload by
these counters.

The two incomplete historical v1.5.0 observations (3.84 MiB at 10 seconds,
26.94 MiB at 15 seconds with more than 22 GiB available) were actual deferrals,
never completed observation windows or runtime passes. Synthetic full-window
extensions exercise the successor predicate, not the missing historical data.
The v1.5.2 source candidate also aligns just the first actual engine
preflight bracket to its last measured endpoint when the pending consumer
interval and that entire bracket are counter-unchanged and the normal
strict step has not already advanced the anchor. Cumulative origin, minimum
headroom, all-high provenance and the prior positive streak are not reset.
Pending/new positives and true unobserved positive gaps retain the original
constraints, and the full 25 samples must still span the required cadence.
The compatible reviewed v1.5.2 consumer must bind the exact future release
and replay this first-sample rule only for that version; historical v1.5.1
receipts retain their original algorithm. Release/installation, actual
independent overlap and cleanup are still separate gates. These are
conservative operational limits, not proof of daily performance or a
hostile same-UID security boundary.

The separately bound focused Mix inventory is authenticated from the durable
consumer reservation before setup. Each focused command gets its own fresh
checkout and exact owned disposable database on the first already reserved
lane port, never a fifth concurrent database. After every focus phase the
engine checks descendant drain, removes the exact Docker allocation, and
proves its ID, name, labels, PG cgroup/PID and port absent before recording
the exact focus artifact digest and proceeding. Only after every focused
allocation is clean may it create the canonical fresh databases, whose
identities and coverage never include those focus databases. Both the focused
and canonical allocation histories remain subject to exact failure cleanup
and archive/recovery. A failed or missing focus cleanup cannot launch the
canonical run. The capacity adapter phase rechecks the consumer's total
reservation (including a peer preparing before its engine) before focus
workspace/database preparation and before canonical database creation.

Each adapter phase (describe, prepare, capacity, focus, discover, gates, shard, verify) echoes
the exact source, generation, seed, deep and closed execution profile:
`name` (dual-four-dot or dual-four-shared), `lane`, `workers` (2 or 4 actual),
`requested_workers` (2 or 4), `schedulers` (2), `ports` (exact fixed prefix),
and `lane_lease` (32 lowercase hex). The consumer must authenticate this from
its own durable generation/lease/actual scope, not caller-provided environment.
All existing exact inventory, test coverage, private work copies, exact
database marker, cleanup and timing publication checks remain.

Before setup the engine independently validates the actual passwd-home active mode, installed exact approved digest, producer's current durable launch identity, and actual supervisor/engine inherited common READ + lane WRITE OFD locks. Ordinary/new exact-eight admission and generic recovery reject the migrated mode. Immutable cache keys include the verified exact engine digest and dual protocol; neither
lane shares writable builds, worktrees, databases, test results or timing
records. Compatible cache payloads use existing verified manifests/key locks
and separately copied/reflinked per-run work. Actual profile and selected
worker count bind timing history.

## Mixing, recovery, rollback, and acceptance

The old installer/archive operation lock is held shared by dual engines and
exclusive for installation or exact-eight operations. The existing canonical
admission mutex serializes actual allocation; legacy or exact-eight active
allocations and unresolved dead/quarantined rows prevent dual work. The
rollback marker precedes even planned dual engine records; no new helper
overwrites old registry evidence. The consumer migration is additionally
required to replace the old accepted common journal with a deliberately
unsupported schema under its original exclusive inode before authorizing
shared ownership. Old supported NewYou work must fail closed even before an
allocation exists; an arbitrary copied old standalone binary is not covered.

A failed/unknown operation retains its exact record/charge. Generic engine
recovery never sweeps a dual lane or releases its dead owner. Initial engine
scoped recovery is deliberately restrictive: `--recover --recover-dual-generation
<generation>` requires a distinct boot and exact physical evidence. It never
claims a missing generation or same-boot tag absence provided authoritative
drain. The consumer's reviewed durable same-boot drain/recovery path must
prove exact whole-operation process, peer, disposable scope, Docker create and
port custody; until that exists, uncertainty prevents further dual admission.
The scoped cleanup additionally proves each assigned name, ID, allocation label, generation label and bound port absent, including not-submitted rows, before terminal-clean. Archive/rollback also holds the original consumer common inode exclusively and requires every outer lane drained, with every live and archived extended record to be
terminal, dead owner, exact scope unpopulated or absent, and physical resources
actually absent under the original locks. It is not a manual marker deletion.
The v1.5.2 registry reader permits v1.5.0/v1.5.1 dual records only if
terminal and marked clean; v1.5.1 must still carry its original valid paging
witness. These historical records remain subject to fresh physical checks,
not a new success receipt or reinterpretation. Before downgrading, the newer
exact compatible engine must archive all clean extended live records under
the existing exclusion and byte-preserving manifests, and the consumer must
complete the separately reviewed clean mode rollback. Never expose a newer
active or unresolved record to an older engine or relabel archived bytes.

Before actual activation: independent source review, isolated release/pin and
legacy-reader rollback tests, new consumer lease and capacity migration,
separate exact worker and persistent database identity guards, combined
mock/subprocess fail-closed tests, and a genuine staged 2+2, 4+2 and 4+4 run
against normal T3 activity. Each lane must retain its independent exact
source/base/tree/generation/seed/deep/coverage and physical cleanup receipt.
Measure total elapsed throughput, both lanes' CPU/memory/swap/pressure,
actual allocations and cap behavior versus a matched ordinary four reference.
No synthetic evidence is an observed simultaneous production readiness claim.
