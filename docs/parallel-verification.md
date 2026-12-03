# Opt-in local parallel verification

`devcore-project verify` runs a clean committed project candidate on native Mise-pinned BEAMs with execution-owned PostgreSQL. It requires Linux with PID file descriptors, Python 3.11 or later, Git, Mise, a C compiler, GNU `cp`, and a local Docker daemon with `postgres:18.6-alpine` already available. It does not pull an image during a run. Existing `run`, `doctor`, `render` and slot commands retain their v1 behavior.

```sh
devcore-project verify --adapter .devcore/verify --seed 17
devcore-project verify --adapter .devcore/verify --workers 2 --wait 120
devcore-project verify --recover
```

Run from the repository root. The explicit committed executable opts this invocation into resource coordination. Only invoke a project adapter you trust as local code. The adapter runs at the exact candidate in a private detached checkout under your user account. This is an isolation contract for cooperating tools, with no privilege boundary between the adapter and that account.

The default upper bound is four workers. Admission chooses one, two, or four according to free loopback ports, CPU affinity and load, memory availability, and free disk. It reserves at least three GiB of available memory for other work and budgets two GiB per shard. It allocates at most four shards across all consenting worktrees under the workstation user. A waiting invocation reaches the front of the queue before it can take capacity. All heavy phases use the same reservation and run sequentially apart from the assigned shards. Waiting is bounded and interruptible. Independent focused tests retain their existing path. The engine rejects an active run if host swap-out rises by one GiB or available memory falls below two GiB. It monitors long-running subprocesses and cache hashing and checks pressure again after application verification and cleanup. Cleanup continues independently of a tripped guard. It never falls back automatically after an execution failure.

Only ports 55434–55437 are eligible. A loopback probe and the registry reservation avoid consenting allocations. Docker's actual loopback bind is the final authority. A bind failure fails the run. Ports 5432, 55432 and 55433 and shared services are outside the engine's management.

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

WELL-245 adapts the supervision, relocatable cache, exact private checkout, longest-processing-time scheduling and validated local timing patterns from NewYou pilot PR #357 at `1fb44ad9a8f55d51e550280d367fc1a0eb65c9e2`, based on `c27efc06a4e3de7790a998c4df3fd9ba20e4738e`. The benchmark source was `7fac87f3e442492de28a665f690a1fd895d7056a`, tree `8ae713866fd06b7254311f705b1fee8c1ce85c71`. WELL-206 preserves the original evidence. Four remained preferred because the six-worker trial crossed the one-GiB host swap-out guard. No eight-worker trial was run. Those figures belong to the original NewYou candidate. The present DevCore fixture verifies engine behavior and does not establish canonical NewYou performance or adoption.
