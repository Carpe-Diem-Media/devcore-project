# Opt-in local parallel verification

`devcore-project verify` runs a clean committed project candidate on native Mise-pinned BEAMs with execution-owned PostgreSQL. It requires Linux with PID file descriptors, Python 3.11 or later, Git, Mise, a C compiler, GNU `cp`, and a local Docker daemon with `postgres:18.6-alpine` already available. It does not pull an image during a run. Existing `run`, `doctor`, `render` and slot commands retain their v1 behavior.

```sh
devcore-project verify --adapter .devcore/verify --seed 17
devcore-project verify --adapter .devcore/verify --workers 2 --wait 120
devcore-project verify --recover
```

Run from the repository root. The explicit committed executable opts this invocation into resource coordination. Only invoke a project adapter you trust as local code. The adapter runs at the exact candidate in a private detached checkout under your user account. This is an isolation contract for cooperating tools, with no privilege boundary between the adapter and that account.

The default upper bound is four workers. Admission chooses one, two, or four according to free loopback ports, CPU affinity and load, memory availability, and free disk. It reserves at least three GiB of available memory for other work and budgets two GiB per shard. It allocates at most four shards across all consenting worktrees under the workstation user. A waiting invocation reaches the front of the queue before it can take capacity. All heavy phases use the same reservation and run sequentially apart from the assigned shards. Waiting is bounded and interruptible. Independent focused tests retain their existing path. The engine rejects an active run if host swap-out rises by one GiB or available memory falls below two GiB. It monitors long-running subprocesses and cache hashing and checks pressure again after application verification and cleanup. Cleanup continues independently of a tripped guard. It never falls back automatically after an execution failure.

For the ordinary profile, only ports 55434–55437 are eligible. A loopback probe and the registry reservation avoid consenting allocations. Docker's actual loopback bind is the final authority. A bind failure fails the run. Ports 5432, 55432, 55433, 55438 (retained DEV), the managed HTTP pool 4220–4240, and shared services are outside verification's management even if unbound.

## Explicit exact-eight profile (1.4.0; adaptive 1.4.1 source candidate, not activated)

The existing default and 1/2/4-worker ceiling semantics are unchanged.
A consumer that has separately reviewed the extended adapter/receipt
contract can explicitly request eight workers, never implicitly:

~~~sh
devcore-project verify --adapter .devcore/verify --exact-workers 8 --wait 1 --deep
~~~

This requests exactly eight workers, each with two BEAM schedulers,
or it defers before application preparation. The explicit disjoint
eligible ports are 55680, 55681, 55682, 55683, 55684, 55685, 55686, 55687.
They are not an extension of the four-port range. No lower worker count
is substituted, and no new execution is started after a failure.
No concurrent verification allocation or unresolved quarantine is
allowed alongside the high profile. The same canonical admission queue,
registry, owner-generation, process, allocation and cleanup rules apply
to all profiles. Nonconsenting work is not seized or terminated.

Before admission, the engine observes 120 seconds of stable effective
memory, affinity/ancestor cgroup CPU quota, pressure and swap activity.
Minimum availability is 19 GiB, at least 18 effective logical CPUs
(and the existing load-aware two-CPU-per-worker budget), 15 GiB disk free,
no swap-out during admission, and bounded memory/IO full pressure.
Immediately recheck before execution, after describe and before database
creation; old observations cannot authorize lengthy setup after resource
drift. During exact-eight work, retain the existing runtime guard and
add an 8 GiB hard available-memory reserve, three one-second samples
below 10 GiB as early stop, strictly less than 64 MiB cumulative swap-out,
sustained memory/IO full pressure, effective CPU quota/affinity changes,
and a 5 GiB runtime disk floor. The 1.4.1 source candidate retains the
three-positive one-second swap-interval early stop unless every observation
in the uninterrupted streak (including baseline or previous endpoint and
forced checkpoints) stays at least 19 GiB available with memory full avg10
at most 1 and I/O full avg10 at most 5. Any observation outside these bands
revokes that exception until a genuinely unchanged periodic swap counter;
that endpoint seeds the next interval. Forced observations between scheduled
interval ticks cannot reset or advance the periodic streak; an observation
at a due tick is the normal periodic sample. A decreased counter fails closed. The
absolute cumulative limit, zero swap-out preflight, all other guards and
ordinary worker behavior remain unchanged. Failed or deferred reservations
remain evidence, not grounds to retry or weaken limits. The resource log
records phase, host effective available memory/CPU/pressure/disk/swap and
owned process counts/RSS samples, not instantaneous peaks or aggregate PSS.

Adapters remain protocol v1 but must explicitly acknowledge the new
execution_profile object (name: "exact-eight", workers: 8, schedulers: 2,
ports: the ordered eight-port list), and echo the exact source,
generation, seed and deep fields in their describe response, before any
cache/DB work. The same source/seed/deep/profile and actual ordered allocations
are retained in the canonical run record. Existing adapters that only
accept 1/2/4 cannot authorize eight setup or issue its receipt. This
negotiation is removed from cache settings after exact acknowledgement;
the adapter's compatible ordinary build settings remain the cache key.
The adapter retains responsibility for independent full test/proof semantics. The same
content-addressed compatible build cache is checked against its manifest
once for control preparation and copied into private writable execution
inputs and shards; no database, proof verdict or test outcome is cached.
Timing history for the exact profile is separate because concurrency
affects scheduling weights. The consumer owns all additional consent
and independent qualification against its normal workflow.

### Exact-profile record compatibility and rollback

Expanded port records remain in the same canonical registry, including
clean terminal records. A legacy executable that does not recognize
these ports fails closed; no old runner can treat an active extended
allocation as free capacity. The engine writes a durable compatibility
marker before publishing the reservation, and explicit high profiles
hold the existing user-local install operation lock. Updated installers
and rollback refuse to change executables while the marker remains.

Before a separately authorized downgrade/update that requires old
record compatibility, stop ALL consenting verification and project
handoffs, finish and preserve application receipts, then inspect any
uncertain ownership through the ordinary verify --recover process.
Do not archive an active, failed-cleanup or quarantined record. Only when
physical cleanup is established may the operator explicitly run:

~~~sh
devcore-project verify --archive-clean-profiles
~~~

This takes the shared install operation and canonical admission locks,
checks that every canonical record is terminal, clean and owner-free,
and independently checks the exact extended generation/child processes,
all submitted container IDs, allocation/name/generation labels and
recorded loopback ports. It performs no database or process cleanup.
It writes per-file checksum/byte manifests and atomically moves complete
clean extended record directories under the private registry's
archived-exact-profiles-v1 directory, retaining evidence unchanged;
the compatibility marker is removed only after durable archival. An
interrupted archive retains the barrier; resume revalidates every
moved record's terminal status, owner identity and exact physical
absence under the reacquired locks, and rejects orphan, corrupt,
duplicate or missing manifests and unreadable evidence. A pending
manifest is valid only for its exact still-live clean row. An unresolved create never becomes
absence merely because a Docker lookup or port probe is empty. Existing
1/2/4 records remain in place. Old-version rollback is safe only after
this procedure and separately authorized verified executable rollback.
A previous installer may not know the marker, so its presence and old
reader refusal are intentionally not a license to use it. Do not remove
the marker manually or hand-edit registry rows.

## Adapter protocol v1

DevCore starts the committed executable through `mise exec -- ./PATH PHASE`. The process reads one JSON request on stdin and returns one JSON object with integer `protocol: 1` on stdout. Put diagnostic output on stderr and return nonzero on failure. The adapter cannot daemonize or remove the inherited `DEVCORE_VERIFY_GENERATION` from subprocess environments. Keep secrets out of adapter output and receipts. DevCore redacts its generated application database password before writing stdout or stderr.

Every request contains `protocol`, a fresh `generation`, the exact `source` with Git head and tree, `seed`, `deep`, and the absolute private `evidence` directory. Log and response files are grouped by phase. Requests contain no credentials. DevCore checks the source again before completion. The project is responsible for any additional binding to a base or merge candidate.

| Phase | Request additions | Required response and responsibilities |
| --- | --- | --- |
| `describe` | None | `cache_paths` lists eligible, initially absent, top-level directories. `cache_inputs` lists additional committed cache-key inputs. `role`, `database`, and `marker` declare the PostgreSQL owner, name and marker prefix. |
| `prepare` | None | `status: "prepared"`. Downloads or compiles compatible reusable inputs, without access to a database. No verdicts or fixture state belong in cache paths. |
| `discover` | `allocation` | `units` maps independent test-unit paths to their blob IDs. Record canonical identities separately in the phase response or project evidence. Discover independently of shard execution. |
| `gates` | `allocation` | `status: "passed"`. Run all required static, compilation and applicable deep checks. The adapter owns deciding when deep proof is required. |
| `shard` | `shard`, `allocation`, `units` | `status: "executed"`. Echo `generation`, `source`, `shard`, `allocation` and the exact assigned `units`. Prepare or migrate the worker's database and run the assigned units with the requested seed. Retain actual outcome evidence for the verifier. |
| `verify` | `units`, `shards`, `allocations` | `status: "complete"`, exact `source` and `generation`, plus a positive integer `durations_us` value for each verified unit. Check every independently discovered identity exactly once, all execution outcomes, and project proof. |

Discovery and gates run sequentially on the control checkout. Their database is the first disposable worker allocation. They may establish the required schema, but must leave no application test fixtures or mutable build state for the workers to inherit. Shards start in independent checkouts with private build copies. The verifier has no database credentials. DevCore validates process status, shard envelopes, candidate freshness and cleanup. Its result is execution evidence. The project remains responsible for issuing its canonical receipt and interpreting its proofs.

Database phases receive `DEVCORE_VERIFY_DB_HOST`, `DEVCORE_VERIFY_DB_PORT`, `DEVCORE_VERIFY_DB_ROLE`, `DEVCORE_VERIFY_DB_NAME`, `DEVCORE_VERIFY_DB_PASSWORD`, and `DEVCORE_VERIFY_DB_ID`. The application role cannot create databases or roles, replicate, bypass RLS, or act as superuser. The database comment is `<marker>:<DB_ID>`. DevCore verifies the version, database owner, restricted role and marker.

For NewYou, declare role and database `new_you_test` and marker prefix `newyou-disposable`. Map the six variables to `TEST_DATABASE_HOST`, `TEST_DATABASE_PORT`, `TEST_DATABASE_USERNAME`, `TEST_DATABASE_NAME`, `TEST_DATABASE_PASSWORD`, and `NEWYOU_DISPOSABLE_TEST_ID`. The later NewYou adapter must use its existing ExUnit formatter and coverage contract, migrations, static gate and Recovery proofs. Its exact-candidate receipt stays with the NewYou handoff executor. See the [native BEAM fixture](../tests/fixtures/verify_adapter.py) for the wire contract.

## Lifecycle, evidence and recovery

The private registry is `~/.local/state/devcore-verification-v1` under the workstation user's actual home. Each invocation records planned, waiting, admitted, preparing, running, verifying, and terminal transitions as they occur. It finishes completed, failed, cancelled or incomplete. The first observed failure and phase logs remain available. A run with unproven cleanup is quarantined and its reservations remain charged. Waiting and admission never kill an active owner.

Recovery compares boot ID, PID and kernel process start time. It signals only matching execution descendants through PID file descriptors. It verifies the exact Docker ID and generation label before cleanup. The engine records whether creation is unsubmitted, uncertain, verified, or confirmed absent. An interrupted create remains uncertain even when a Docker inventory snapshot is empty. Recovery can reconcile a late container using the pre-recorded allocation label and generation. A recorded ID is checked directly, including after a rename. Conflicting ownership stays quarantined. If an uncertain allocation never appears, recovery retains its reservation until an operator establishes a definitive outcome. An empty name or label lookup cannot clear it.

Run ordinary `devcore-project verify --recover` first to remove any late containers with verified ownership. For an abandoned create that remains uncertain, an operator may use `devcore-project verify --recover --confirm-drained-absent GENERATION:PORT` **only after independently establishing that the original Docker request can no longer complete**, for example when the daemon process that received it has already exited and the current daemon has finished loading its container state. This command does not restart Docker. Use the generation and port in the retained run record. DevCore refuses confirmation while the owner or a tagged process is alive, any related Docker inventory entry exists, or the port is occupied. It records the confirmation in the run and releases capacity through ordinary recovery. Leave the allocation quarantined when the request outcome cannot be established. Recovery leaves an incomplete result incomplete. No result is reused as a verdict.

The cache key includes platform, compiler, the resolved Mise BEAM runtime, pinned tool and lock inputs, project config and adapter content. A content manifest validates each restored cache. Publication is atomic, mutable worker copies are private and escaping links are refused. Timing weights use bounded rolling observations from complete verified runs with matching file blobs and runtime profile. Unknown units get a positive fallback. A failed run publishes no new timing observations. Use `--cold` to measure fresh preparation without deleting an existing cache.

The evidence directory contains the execution plan, phase results, process and pressure samples, PostgreSQL observations and final cleanup status. Retain first-failure diagnostics and use `--recover` after an interruption. Only remove completed evidence or unneeded validated cache entries when the engine is quiescent. For rollback, use the existing serial project workflow and the checksum-verified DevCore rollback procedure. This command does not activate managed slots or change the default.

## Extraction provenance

WELL-245 adapts the supervision, relocatable cache, exact private checkout, longest-processing-time scheduling and validated local timing patterns from NewYou pilot PR #357 at `1fb44ad9a8f55d51e550280d367fc1a0eb65c9e2`, based on `c27efc06a4e3de7790a998c4df3fd9ba20e4738e`. The benchmark source was `7fac87f3e442492de28a665f690a1fd895d7056a`, tree `8ae713866fd06b7254311f705b1fee8c1ce85c71`. WELL-206 preserves the original evidence. Four remained preferred because the six-worker trial crossed the one-GiB host swap-out guard. No eight-worker trial was run in that original extraction. Those figures belong to the original NewYou candidate. The present DevCore fixture verifies engine behavior and does not establish canonical NewYou performance or adoption.
