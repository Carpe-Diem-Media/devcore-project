# Changelog

## 1.5.2, private source candidate (WELL-586)

- Align a quiet, fully measured first dual engine preflight observation with
  its real endpoint, without losing the consumer's cumulative paging origin,
  historical minimum, or positive streak. Pending/new positive intervals,
  genuine observation gaps, complete 120-second cadence and all resource,
  ownership and cleanup limits remain strict.
- Require a new exact compatible consumer pin and version-bound receipt
  replay. Read v1.5.0 and v1.5.1 exact dual records only when terminal and
  marked clean, preserving the mandatory v1.5.1 paging witness and all fresh
  physical archive checks. No old active or quarantined record is eligible;
  this is source-only, not a release, installation or activation.

## 1.5.1, private source candidate (WELL-586)

- Permit tightly bounded, isolated global paging during dual-four
  admission only with complete measured high-headroom and pressure evidence.
  Carry the authenticated consumer paging origin through the complete
  preflight, fresh admission, setup and existing strict runtime cumulative
  limit; no automatic retry, counter reset, own-scope swap or resource-cap
  change. Require the new exact compatible project consumer pin and
  scope witness before any runtime qualification. Old ordinary/exact-eight
  behavior remains unchanged. Source-only, not a release or activation.

## 1.5.0, private source candidate

- Add explicit Dot/shared dual-four profile with one canonical aggregate
  admission authority, distinct fixed disposable pools, actual application
  scope and database resource budgets, typed per-phase custody, and
  scoped fail-closed recovery. Workstation activation remains blocked on
  the independently reviewed project lease migration and real concurrency
  qualification. Ordinary and exact-eight profile behavior is preserved.
- Keep ticket-scoped dual Mix work in fresh individually owned disposable
  allocations and private workspaces, with complete physical cleanup and
  exact retained evidence before canonical shard databases can be created.
  Bind the required focus inventory to the consumer reservation and obtain
  whole-operation capacity evidence before each focus and canonical setup.

## 1.4.1, unreleased

- Make the exact-eight early swap-interval guard sensitive to the existing
  admission-grade headroom and pressure bounds across every observed sample.
  Preserve the strict cumulative 64 MiB limit and all other existing safeguards;
  ordinary one/two/four-worker behavior is unchanged. Report distinct runtime
  resource stop reasons. Source candidate only; release and consumer adoption
  remain separately reviewed.

## 1.4.0, released 2026-12-30

- Add the explicit exact-eight-or-defer verification profile with independent
  loopback allocations, typed adapter acknowledgement, conservative admission
  and runtime pressure guards. Ordinary one/two/four-worker behavior is unchanged.
- Preserve canonical verification evidence and require clean-only archival with
  fresh ownership absence checks before a compatible version change. Project
  adoption, executable installation and default activation remain separate.

## 1.3.1, unreleased

- Reap exited adopted children during active verification phases while retaining
  each direct adapter's exit status. Proof adapters can confirm the disappearance
  of a terminated process group before finishing.

## 1.3.0, released 2026-12-03

- Add opt-in native BEAM verification with a versioned project adapter, conservative
  cross-worktree admission, and execution-owned PostgreSQL.
- Add private build inputs, adaptive scheduling, exact execution evidence and
  recovery. The existing single-executable install and rollback format is retained.

## 1.2.1, unreleased

- Wait up to 30 seconds for the exact pre-mutation lock-contention outcome when
  rendering a managed command's private environment. Legacy mutation commands
  retain their nonblocking admission; unknown failures are never retried.
- Close the mutation-lock directory descriptor once, preserving the static busy
  diagnosis instead of masking it with a bad-descriptor traceback.
- Add temporary-resource contention, parallel binding, timeout, cancellation and
  negative tests. Allocation, cleanup targets and the approved manifest are unchanged.

## 1.2.0, unreleased

- Add opt-in NewYou slots 01 through 20, HTTP ports 4221 through 4240, atomic private leases and fresh TEST database/role generations.
- Add least-privilege administrative provisioning, exact ownership/client cleanup guards, verified owner manifest approval, retained failures and conservative crash quarantine.
- Refuse managed provisioning before credentials or role creation unless legacy TEST denies PUBLIC CONNECT. Any existing-allocation ACL change requires separate owner authorization.
- Reuse the existing renderer for command-local environments, supervise descendants, redact known secrets and bound heavy Mix concurrency separately from focused tests.
- Document the separate NewYou integration, PLT/application proof, activation and rollback obligations. No workstation installation, existing database reset, release publication or activation is part of this source change.

## 1.1.0 (released 2026-10-23)

Backward-compatible contract extension for explicit supplemental-secret delivery.

- Add optional `SUPPLEMENTAL_SECRETS` project declaration pointing at a tab-separated binding map: `PROFILE<TAB>ENV_VAR<TAB>SECRET_KEY`. `dev` and `test` bind to their respective profiles; shared `all` bindings apply in `dev`, `test`, and `all` contexts.
- Deliver declared workstation-local secrets into rendered profiles and `run` without generation, rotation, or provisioning semantics for supplemental secrets.
- Preserve existing v1 owner-only consumers. Supplemental-secret delivery is an optional, backward-compatible v1 contract extension.
- Scrub every declared supplemental `ENV_VAR` from the parent environment before `run` applies governed profile values. `run PROFILE` requires only bindings applicable to that profile.
- Fail closed when an applicable supplemental secret is missing; reject duplicate `(profile, env_var)` bindings, reserved owner token/key collisions, and ambiguous profile overlap during validation.
- Validate supplemental values in Bash only (never via child-process argv) using the portable literal grammar `^[A-Za-z0-9._:/+=,@%_-]+$` so rendered shell-sourced env files remain safe. Shell-active values are intentionally unsupported in v1.1.0.

Release provenance: tag [`v1.1.0`](https://github.com/JCSchoeman96/devcore-project/releases/tag/v1.1.0) points exactly to source commit `60f2ef09e52abca7b20f1572795579a549ba9d61`. Post-merge CI run `39967037057` passed on that commit. The `devcore-project` asset SHA-256 is `df7dd3263197d33416b99699b5f09ee2b37bb4a45f55cc2a7bb4164dbbff9568`. This release is backward compatible; durable Ticketing adoption remains TICK-42.

## 1.0.1 (released 2026-10-23)

The first repository-owned baseline adopts the behavior of the installed workstation snapshot, with an explicit version bump and canonical source history.

- Retain the stdin-based PostgreSQL ownership query from the installed snapshot. The recovered archive passes a psql variable expression through `-c`, where psql-specific variable interpolation is unsupported.
- Add automated tests for the v1 consumer contract, secret-safe output, profile rendering, mocked activation and doctor flows, and user-local installation and rollback.
- Add checksum-verified installation and backup-based rollback. The installer does not run as root.
- Preserve first-match configuration parsing across project, workstation, and secret files; reject unknown render and run profiles.
- Send PostgreSQL doctor fallback passwords through Docker stdin instead of Docker client arguments.
- Preserve both legacy artifacts with their original checksums and document their provenance limits.

Release provenance: tag [`v1.0.1`](https://github.com/JCSchoeman96/devcore-project/releases/tag/v1.0.1) points to source commit `1266b221af90c318db54306eeb926afb873088c6`. Post-merge CI run `39944654664` passed on that commit. The `devcore-project` asset SHA-256 is `7b9c5a17abcc3d5591e3ba872b87f4ec27cf17bf367ddc9b8e8bb6716b2b030d`. Existing v1-style consumer `.devcore/` declarations remain compatible.
