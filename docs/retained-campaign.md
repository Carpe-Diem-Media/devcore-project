# Retained NewYou campaign allocation

This contract is for one owner-approved, retained NewYou DEV campaign. It is
separate from managed TEST slots and the disposable verification databases.
It trusts the workstation owner, Docker administrator, approved source and
cooperating DevCore tools. It is not a privilege boundary against that account.

Implementation approval does not authorize installation, provisioning, live
provider requests or cleanup. Each such action needs its own applicable gate.
Do not use `activate` or managed slots to create the campaign allocation.

## Preparing the exact proposal

Use a clean, reviewed DevCore commit and clean NewYou commit. Record their exact
commit IDs, the NewYou tree ID, the SHA-256 of the DevCore executable to be
invoked, the locally available PostgreSQL 18.6 image ID, the absolute checkout
roots and the agreed expiry as a Unix timestamp. No image is pulled implicitly.
The preflight currently accepts only the image, daemon identity and host UID for
which the private bootstrap mount was tested.

With `umask 077`, save the output of `devcore-project campaign manifest` to an
owner-only private file, passing `--image-id`, `--devcore-source`,
`--devcore-root`, `--project-source`, `--project-tree`, `--project-root`,
`--executable-sha256` and `--expires-at`. Use `campaign approval-text
--manifest <private-file>` to obtain the exact digest-bound approval text. The
owner must approve that text in a comment on the DevCore GitHub issue or PR.
`campaign authorize --manifest <private-file> --approval <comment-url>` records
the verified receipt. A separate explicit provisioning decision is required
before `campaign provision`; the command rechecks the receipt, source, image,
port and target immediately before creating the allocation.

After provisioning, `campaign run-intent --expires-at <unix-time> --
<absolute-command> [arguments...]` prints an intent. Save it as an owner-only
private file and obtain the matching `campaign run-approval-text --intent
<private-file>`. The owner approves that exact text before `campaign run
--intent <private-file> --approval <comment-url>`. Do not put credentials in
the command or its arguments.

After the approved retention period, `campaign cleanup-intent` prints the exact
cleanup intent and approval text. An owner must separately approve that cleanup
before `campaign cleanup --approval <comment-url>`. These commands are a packet
for the owner; preparing it does not itself authorize live operations.

## Ownership and retention

The proposal binds the exact DevCore and NewYou commits, NewYou tree, executable
digest, image ID, allocation ID, generation, deadline and resource names. The
endpoint is loopback port 55438, with database `new_you_campaign`, restricted
application role `new_you_campaign_app`, administrator owner
`devcore_campaign_admin` and marker `newyou-campaign:<allocation-id>`. DevCore
creates distinct private credentials. The allocation is retained after a run;
process exit and expiry do not delete it.

The private registry records authorization and resource identities before
operations. Interrupted or uncertain creation, execution or cleanup is
quarantined; recovery does not guess resource ownership or automatically delete
data. `campaign status` reads the registry and `campaign recover` records an
interrupted operation. Preserve the registry, credentials and provider evidence
under owner-only permissions. A quarantined allocation needs owner-directed
reconciliation; do not retry destructive operations by name.

## Binding and execution

The approved NewYou commit must contain the reviewed campaign binding and its
`.devcore/campaign-binding.json` marker. The marker alone is not proof that the
binding is correct. DevCore passes the private registry path, canonical manifest
digest, private application password-file path, owner approval URL and
generation to the child. NewYou must accept only DEV and the exact active
registry, validate the source and deadline, check database identity and role on
every physical connection, deny storage create/drop/reset, and suppress ambient
queues and provider consumers. Ordinary DEV and TEST must remain unchanged.
The manifest digest is SHA-256 over sorted, compact JSON encoded as UTF-8, with
non-ASCII characters preserved rather than converted to Unicode escape sequences.
Proposal strings and command arguments cannot contain control characters. The
producer also checks that the active registry fits NewYou's 65,536-byte limit.

Run intent binds the allocation, generation, manifest digest, exact command
arguments and a deadline no later than the manifest expiry. Arguments are
recorded in private evidence and must not contain passwords, tokens or other
secrets. Separate owner approval binds the intent digest. Cooperating campaign
operations share an exclusive lock. The supervisor tracks the child and its
descendants; an uncertain drain, prohibited background process, identity
mismatch or interrupted operation quarantines the allocation.

The supervisor does not provide a network firewall. The separate network-closed
rehearsal and WELL-194 transport-budget enforcement still require their own
evidence before live execution. No provider, receiver or tunnel is activated by
the allocation procedure.

## Cleanup

Cleanup requires separate owner approval for the exact manifest digest,
generation, container ID, volume name and creation nonce. It holds the
cooperating-tool lock, verifies the container, mount, volume labels and database,
checks for clients, and requests PostgreSQL smart shutdown with SIGTERM. An
uncertain shutdown or identity mismatch quarantines the allocation. The
container and named volume are rechecked immediately before their removal, and
release is recorded only after their absence is verified. Docker does not offer
an atomic label-conditional named-volume delete. This contract assumes other
Docker operators do not mutate campaign resources concurrently.
