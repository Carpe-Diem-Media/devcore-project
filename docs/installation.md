# Installation and update

Status: current user-local installer. DevCore `1.1.0` passed disposable-HOME clean-install, upgrade, checksum-failure, and rollback checks. TICK-49 installed the published executable through this installer after fresh-download verification.

The 1.3.0 release candidate retains the checksum-verified single executable. Its opt-in verification command has additional runtime requirements documented in [parallel verification](parallel-verification.md).

## Requirements

Use Bash, GNU `date` with nanosecond formatting, `flock`, `stat`, `sha256sum`, `awk`, `install`, `mktemp`, `mv`, and a non-root user account. Install and update use the same checksum-verifying script.

## Install or update

Download the executable and checksum file from an authorized release in the canonical `Carpe-Diem-Media/devcore-project` repository. Historical versioned release links below preserve their original provenance. Verify the checksum before installation, then pass the exact release version and digest to the installer:

```sh
gh release download v1.1.0 --repo Carpe-Diem-Media/devcore-project \
  --pattern devcore-project --pattern devcore-project.sha256
sha256sum --check --status devcore-project.sha256
expected_sha256="$(awk 'NR == 1 { print $1 }' devcore-project.sha256)"
bash install/install.sh \
  --source ./devcore-project \
  --version 1.1.0 \
  --sha256 "$expected_sha256"
```

Version `1.1.0` is published as [`v1.1.0`](https://github.com/JCSchoeman96/devcore-project/releases/tag/v1.1.0), from source commit `60f2ef09e52abca7b20f1572795579a549ba9d61`. Its executable SHA-256 is `df7dd3263197d33416b99699b5f09ee2b37bb4a45f55cc2a7bb4164dbbff9568`. It preserves existing owner-only v1 consumers and adds optional, backward-compatible supplemental-secret delivery. See the [changelog](../CHANGELOG.md) for the contract extension and its limitations.

The installer validates the supplied digest, the executable's embedded version, its Bash syntax, and its interpreter line before writing. It installs to `~/.local/bin/devcore-project` with mode `0700`. Install, update, and rollback share an exclusive non-blocking lock at `~/.local/bin/.devcore-project-operation.lock`; an overlapping operation fails without changing the executable. The lock must be owned by the current user and have mode `0600`; symlinks and non-regular lock paths are rejected. The kernel releases the lock when the process exits. Updates stage the verified file in the same directory and atomically replace the target. If a prior target exists, the installer saves a mode `0700` copy as `devcore-project.previous.<global sequence>.<nanosecond UTC timestamp>.<pid>` before replacement. The fixed-width global sequence determines rollback order, so wall-clock adjustments cannot reorder backups; the timestamp and PID remain diagnostic metadata. It refuses symlink targets, symlinked `~/.local` or `~/.local/bin` directories, and paths that resolve outside `HOME`.

The installer never downloads unpinned content, uses `sudo`, or changes the user's installed command unless the user runs it. Failed verification leaves the existing executable untouched.

For the explicit exact-eight source candidate (1.4.0), extended canonical
verification records deliberately block older executables. The installer
and rollback also reject the durable exact-profile compatibility marker.
Recover any unresolved runs, finish all project receipt consumers, and
follow the reviewed [clean archival procedure](parallel-verification.md#exact-profile-record-compatibility-and-rollback)
before an explicitly authorized installer/rollback operation. It uses
the same operation lock and preserves complete evidence with manifests;
never directly remove the marker or switch versions while a high
profile owns resources. Release, installation and consumer activation
remain separate reviewed steps.

## Roll back

Run:

```sh
bash install/rollback.sh
```

Rollback selects the valid backup with the greatest global sequence, validates its Bash syntax and version marker, stages it in the same directory, and atomically restores it. The replaced executable is kept as `devcore-project.rolled-back.<nanosecond UTC timestamp>.<pid>`. Rollback rejects symlink targets and does not accept a caller-supplied destination path.

## Release asset contract

Each release must attach the executable as `devcore-project` and its SHA-256 manifest as `devcore-project.sha256`. CI and the release process must derive both from the exact tagged commit. The checksum authenticates bytes against the release manifest; it is not a digital signature. Do not tag or install a release until its exact source and checks have been reviewed and release authorization is recorded.
