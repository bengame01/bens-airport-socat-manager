# BOOS Socat v1.1.16 – release candidate preparation
Date: 2026-12-29 (UTC+8).

This branch is prepared for approval. Do not publish to main until authorized:
v1.1.15 automatically installs a newer version when an interactive manager
starts. Publishing the manifest to main enables this behavior across eligible
existing installations. Do not run a batch deployment.

## Validation
- Four sampled earlier versions and 26 isolated regression/transaction tests
  passed (including realistic Ubuntu os-release VERSION).
- First authorized real-host installation safely aborted at staged manager
  verification because the shell installer version was shadowed by VERSION
  in /etc/os-release. The old manager remained intact and backups existed.
- The shell installer now uses INSTALLER_VERSION; the embedded manager bytes
  are unchanged. The regression tests passed again.
- Retried on the same authorized Ubuntu 24.04 host: v1.1.16 installed; five
  fixed IDs initialized; all 15 existing services and listeners remained
  active, service PIDs/start timestamps and tracked configuration hashes
  unchanged. No firewall, BBR/fq or existing rule changes.
- No real traffic throughput or every-host compatibility conclusion.

## Staged release
- releases/v1.1.16/install-dual.sh and its checksum are byte-identical
  to the locally validated installer and checksum.
- updates/dual.json on this development branch points to the staged payload.
- Previous releases are retained.
- tests/check-release-v1.1.16.py checks manifest/payload/embedded source
  consistency, checksums, Bash syntax and reported version.
- Production main manifest must remain v1.1.15 until explicit approval.

## Release / rollback gate
Before publication, compare main's current head with the original base,
verify every candidate file and release payload, then atomically promote
the approved reviewed commit (no partial release). No server commands.
If there is a problem, stop future auto-upgrades by restoring the previous
manifest and root installer coherently using a new corrective commit.
This will not automatically downgrade machines already on v1.1.16;
per-host rollback needs separate authorization and compatible backups.
