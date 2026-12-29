# Stage C — BOOS Socat v1.1.16 isolated acceptance

Date: 2026-12-29 (UTC+8).
Development branch only. Do not merge or promote to main; Stage D VPS validation and Stage E release approval still required.

## Change
The prior installer could replace the manager before discovering a launcher failure.
The candidate now stages and verifies both programs before publication, checks the
backup hash and final manager version, and rolls back transaction-owned files on
ordinary errors, INT or TERM. It refuses to overwrite externally replaced files
during rollback; logs an incomplete rollback if restoration cannot be verified.
The prior manager is saved and restored byte-for-byte on the tested failures.
Existing config, fixed-ID index, systemd units and legacy state are not changed.
Manager code, unit rendering and production auto-update manifest remain unchanged.

## Results
- 12 fixed-ID and integrity regression tests: PASS.
- 14 installer transaction tests: PASS.
  - Existing original managers v1.1.5, v1.1.9, v1.1.14, v1.1.15: PASS.
  - Fresh installation and repeated install: PASS.
  - Dry run without changes: PASS.
  - Unknown manager and launcher: refusal PASS.
  - Corrupt previous-manager backup: refusal before swap PASS.
  - Swap failure: previous manager preserved PASS.
  - Incorrect installed version after swap: previous manager restored PASS.
  - Launcher link failure on upgrade and fresh install: rollback PASS.
  - Launcher post-link corruption: rollback PASS.
- Installer SHA256 verification: PASS.
- Simulated configuration, fixed-ID index, legacy config, systemd units and
  sysctl sentinel files were unchanged byte-for-byte in every transaction test.
- APT and systemctl stubs were never invoked.

## Reproduce
On a non-production checkout:
    python3 tests/test-fixed-ids.py
    python3 tests/test-installer-transaction.py
    sha256sum -c install-dual.sh.sha256

The latter test runs redirected outer shell installer logic using temporary
paths and stubs, with original embedded manager and launcher bytes. Root and
OS checks are simulated; no real VPS, services or networking were used.
Old manager test fixtures are extracted from existing release installers in
the repository, not synthetic hashes.

## Limitations
Not a live deployment. Real systemd services, dependency installation,
network throughput, power loss/SIGKILL, filesystem failures during restoration,
and older versions outside the four sampled releases are not validated.
Rollback cannot promise reversal of package-manager operations; it applies to
the manager and launcher, not package installations or catastrophic failures.
Same-source checksums do not replace a signature. If a rollback cannot be
verified, leave backups in place and investigate manually.
The test candidate is not an official release. Production manifest: v1.1.15.
