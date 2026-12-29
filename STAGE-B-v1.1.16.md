# BOOS Socat v1.1.16 — Stage B (development only)

Base: v1.1.15, commit f0a11c9e7c08641af4a2516961d3a91b9d8b37d3.
**Do not merge into main or publish an update until Stage C/D approval.**
The production update manifest remains v1.1.15; this branch is not a release.

## Fixed relay IDs
- At first interactive launch, verified existing rules receive the old visible
  ascending-port numbers. Unverified rules cannot be selected. A repaired rule
  not yet registered receives a new ID later.
- The private index is /etc/bens-socat-dual/relay-ids.v1. IDs are tied to the
  local port; deleting a relay reserves the ID, and recreating that same port
  uses the same ID. Different ports never reuse a reserved ID. Failed additions
  may reserve an ID too. IDs are local to each server, not shared across VPS.
- Only the ID index is written by initialization. Existing JSON rule files and
  systemd units are unchanged. The index is written atomically under the
  existing manager lock, with checksummed private snapshots in
  /var/backups/bens-socat-dual/. Invalid or missing indexed data (when backup
  evidence exists) stops operations; do not delete the index or backups.
- --list does not create/modify the index; unassigned IDs are labelled as
  previews, and are not selectable. Selection uses actual stable IDs, not row
  offsets; gaps are acceptable. Existing menu options 1–9 and 0 are unchanged.

## Installer changes
Known v1.1.15 manager SHA256 is accepted; earlier allowlisted hashes are retained.
The installer checks its program snapshot and staged version, and checks the
installed version before declaring the replacement successful. Same-source
SHA256 checks are not signatures. Existing auto-update behavior is unchanged.
No change to TCP unit rendering, BBR/fq, firewall, DNS, V2bX, or legacy manager.
UDP remains unsupported. No automatic production release is part of this stage.

## Local validation
Run: python3 tests/test-fixed-ids.py
Run: bash -n install-dual.sh && sha256sum -c install-dual.sh.sha256

12 isolated tests passed: migration and unchanged rule/unit bytes; add/delete
and ID reuse; read-only list; corrupt/duplicate/missing/symlink index;
unverified rules; selection gaps; backup hashes; failed update hash rejection;
embedded manager consistency and installer syntax/version. Service rendering
was also compared byte-for-byte to v1.1.15, and old manager SHA256 acceptance
verified. No actual service activation or installer upgrade/rollback tested.

Stage C: simulated installation/rollback failures and old-version upgrades.
Stage D: designated VPS dry run and real connection verification, with approval.
Stage E: prepare versioned installer, update manifest, and release only after
approval. Do not merge this branch as-is.
