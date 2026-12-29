#!/usr/bin/env python3
"""Run installer shell logic with redirected filesystem and fail-closed command stubs.

Only the outer shell paths/root check are adapted; embedded programs and
hash checks stay byte-identical. No root, package installs or systemd calls.
"""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SOURCE=(ROOT/"install-dual.sh").read_text()
VERSIONS=("1.1.5","1.1.9","1.1.14","1.1.15")

def embed(text, key):
    return text.split("cat <<'"+key+"'\n",1)[1].split("\n"+key,1)[0]+"\n"

def fixture(version):
    return (ROOT/"releases"/("v"+version)/"install-dual.sh").read_text()

class Installer(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="boos-txn-")
        self.addCleanup(self.tmp.cleanup)
        self.r=Path(self.tmp.name)
        for d in ("usr/local/bin","usr/local/sbin","etc/bens-socat-dual","etc/systemd/system","var/backups/bens-socat-dual","run/systemd/system","run/lock","usr/bin","stubs"):
            (self.r/d).mkdir(parents=True,exist_ok=True)
        self.dest=self.r/"usr/local/sbin/socat-manager-dual"
        self.launch=self.r/"usr/local/bin/boos"
        self.cfg=self.r/"etc/bens-socat-dual"
        self.back=self.r/"var/backups/bens-socat-dual"
        self.log=self.r/"command.log"
        (self.r/"etc/os-release").write_text('ID=ubuntu\nVERSION_ID="24.04"\nVERSION="24.04.5 LTS (Noble Numbat)"\nPRETTY_NAME="Ubuntu 24.04.5 LTS"\n')
        self.write_exec(self.r/"usr/bin/socat","#!/bin/sh\nexit 99\n")
        for name in ("systemctl","apt-get","ss"):
            self.write_exec(self.r/"stubs"/name, '#!/bin/sh\necho "$0 $*" >> "$TEST_LOG"\nexit 99\n')
        self.wrapper("python3", 'if [[ "${FAULT:-}" == version && "${1:-}" == "$TEST_DEST" && "${2:-}" == --version ]]; then echo "0.0.0"; exit 0; fi')
        self.wrapper("ln", 'if [[ "${FAULT:-}" == launcher && "${@: -1}" == "$TEST_LAUNCH" ]]; then exit 1; fi; if [[ "${FAULT:-}" == launcher_corrupt && "${@: -1}" == "$TEST_LAUNCH" ]]; then /usr/bin/ln "$@" && printf "corrupt" > "$TEST_LAUNCH"; exit $?; fi')
        self.wrapper("mv", 'if [[ "${FAULT:-}" == swap && "${@: -1}" == "$TEST_DEST" ]]; then exit 1; fi')
        self.wrapper("cp", 'if [[ "${FAULT:-}" == backup && "${@: -1}" == */socat-manager-dual.previous ]]; then printf "corrupt" > "${@: -1}"; exit 0; fi')
        # Simulated existing services, legacy config, fixed IDs and other sentinel files.
        for name,data in {
            "etc/bens-socat-dual/25445.json":b'{"port":25445,"ingress":"dual","host":"192.0.2.1","dest":443,"egress":"4"}\n',
            "etc/bens-socat-dual/relay-ids.v1":b'{"schema":1,"ports":{"25445":1}}\n',
            "etc/systemd/system/bens-socat-dual-25445.service":b"existing service\n",
            "etc/legacy-socat.conf":b"legacy, unchanged\n",
            "etc/sysctl.conf":b"bbr sentinel\n",
        }.items(): (self.r/name).write_bytes(data)
        self.protected={p:p.read_bytes() for p in (self.r/"etc").rglob("*") if p.is_file()}
        # Replace only outer shell paths, leave both heredoc payloads unchanged.
        chunks=SOURCE.split("cat <<'DUAL_SOURCE'\n",1)
        manager,after=chunks[1].split("\nDUAL_SOURCE",1)
        mid,after=after.split("cat <<'BOOS_LAUNCHER'\n",1)
        launcher,tail=after.split("\nBOOS_LAUNCHER",1)
        def redirect(x):
            for prefix in ("/usr/local/bin","/usr/local/sbin","/etc/","/var/backups/","/run/","/usr/bin/socat"):
                x=x.replace(prefix,str(self.r)+prefix)
            return x.replace('[[ $EUID -eq 0 ]]','[[ 1 -eq 1 ]]')
        adapted=redirect(chunks[0])+"cat <<'DUAL_SOURCE'\n"+manager+"\nDUAL_SOURCE"+redirect(mid)+"cat <<'BOOS_LAUNCHER'\n"+launcher+"\nBOOS_LAUNCHER"+redirect(tail)
        self.script=self.r/"test-installer.sh"
        self.script.write_text(adapted)
        assert embed(adapted,"DUAL_SOURCE")==embed(SOURCE,"DUAL_SOURCE")
        assert embed(adapted,"BOOS_LAUNCHER")==embed(SOURCE,"BOOS_LAUNCHER")
        self.env=dict(os.environ,PATH=str(self.r/"stubs")+":"+str(self.r/"usr/local/bin")+":/usr/bin:/bin",TEST_LOG=str(self.log),TEST_DEST=str(self.dest),TEST_LAUNCH=str(self.launch))

    def write_exec(self,p,data):
        p.write_text(data); p.chmod(0o755)

    def wrapper(self, name, logic):
        binary=shutil.which(name)
        self.write_exec(self.r/"stubs"/name, '#!/bin/bash\n'+logic+'\nexec '+binary+' "$@"\n')

    def old(self,ver="1.1.15",launcher=True):
        old=fixture(ver)
        self.write_exec(self.dest,embed(old,"DUAL_SOURCE"))
        if launcher:self.write_exec(self.launch,embed(old,"BOOS_LAUNCHER"))
        return self.dest.read_bytes()

    def execute(self,mode="--install",fault=""):
        result=subprocess.run(["bash",str(self.script),mode],env=dict(self.env,FAULT=fault),capture_output=True,text=True,timeout=20)
        for p,old in self.protected.items(): self.assertEqual(p.read_bytes(),old)
        self.assertFalse(self.log.exists(),self.log.read_text() if self.log.exists() else "")
        self.assertEqual(list(self.dest.parent.glob(".socat-*")),[])
        self.assertEqual(list(self.launch.parent.glob(".boos-*")),[])
        return result

    def success(self,res):
        self.assertEqual(res.returncode,0,res.stdout+res.stderr)
        self.assertEqual(self.dest.read_text(),embed(SOURCE,"DUAL_SOURCE"))
        self.assertEqual(self.launch.read_text(),embed(SOURCE,"BOOS_LAUNCHER"))

    def failure(self,res):
        self.assertNotEqual(res.returncode,0,res.stdout+res.stderr)

    def check_backups(self):
        for manifest in self.back.rglob("SHA256SUMS"):
            for line in manifest.read_text().splitlines():
                h,name=line.split("  ",1)
                self.assertEqual(hashlib.sha256((manifest.parent/name).read_bytes()).hexdigest(),h)

    def test_legacy_1_1_5(self): self.old("1.1.5"); self.success(self.execute()); self.check_backups()
    def test_legacy_1_1_9(self): self.old("1.1.9"); self.success(self.execute()); self.check_backups()
    def test_legacy_1_1_14(self): self.old("1.1.14"); self.success(self.execute()); self.check_backups()
    def test_legacy_1_1_15(self): self.old(); self.success(self.execute()); self.check_backups()
    def test_fresh_install_and_idempotence(self):
        self.success(self.execute())
        snapshots=set(self.back.iterdir())
        self.success(self.execute())
        self.assertEqual(snapshots,set(self.back.iterdir()))
    def test_dry_run_no_changes(self):
        old=self.old()
        result=self.execute("--dry-run")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.dest.read_bytes(),old)
        self.assertEqual(list(self.back.iterdir()),[])
    def test_unknown_old_version_refused(self):
        self.write_exec(self.dest,"#!/bin/sh\nexit 0\n")
        old=self.dest.read_bytes()
        self.failure(self.execute())
        self.assertEqual(self.dest.read_bytes(),old)
        self.assertFalse(self.launch.exists())
    def test_unknown_launcher_refused(self):
        old=self.old(launcher=False)
        self.write_exec(self.launch,"#!/bin/sh\nexit 0\n")
        launch=self.launch.read_bytes()
        self.failure(self.execute())
        self.assertEqual(self.dest.read_bytes(),old)
        self.assertEqual(self.launch.read_bytes(),launch)
    def test_backup_corruption_prevents_swap(self):
        old=self.old()
        self.failure(self.execute(fault="backup"))
        self.assertEqual(self.dest.read_bytes(),old)
    def test_swap_failure_preserves_old(self):
        old=self.old()
        self.failure(self.execute(fault="swap"))
        self.assertEqual(self.dest.read_bytes(),old)
        self.check_backups()
    def test_post_swap_version_failure_rolls_back(self):
        old=self.old()
        res=self.execute(fault="version")
        self.failure(res)
        self.assertIn("previous manager restored",res.stderr)
        self.assertEqual(self.dest.read_bytes(),old)
        self.check_backups()
    def test_launcher_install_failure_rolls_back_upgrade(self):
        old=self.old(launcher=False)
        res=self.execute(fault="launcher")
        self.failure(res)
        self.assertIn("previous manager restored",res.stderr)
        self.assertEqual(self.dest.read_bytes(),old)
        self.assertFalse(self.launch.exists())
        self.check_backups()
    def test_launcher_post_link_corruption_rolls_back(self):
        old=self.old(launcher=False)
        res=self.execute(fault="launcher_corrupt")
        self.failure(res)
        self.assertIn("Launcher verification failed",res.stderr)
        self.assertIn("previous manager restored",res.stderr)
        self.assertEqual(self.dest.read_bytes(),old)
        self.assertFalse(self.launch.exists())
        self.check_backups()
    def test_launcher_install_failure_rolls_back_fresh(self):
        self.failure(self.execute(fault="launcher"))
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.launch.exists())
        self.check_backups()

if __name__=="__main__": unittest.main(verbosity=2)
