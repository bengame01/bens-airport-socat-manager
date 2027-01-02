"""Run actual installer transaction against redirected fixture paths, never the host."""
import base64,hashlib,pathlib,re,subprocess,tempfile,os,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
NEW=(ROOT/"releases/v1.2.3/install-dual.sh").read_text()
OLD=(ROOT/"releases/v1.2.1/install-dual.sh").read_text()
def archive(script):
    return base64.b64decode(script.split("base64 -d <<'DUAL_ARCHIVE'\n",1)[1].split("\nDUAL_ARCHIVE",1)[0])
class Installer(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=pathlib.Path(t.name)
        for d in ["usr/local/sbin","usr/local/bin","usr/bin","etc/bens-socat-dual","var/backups/bens-socat-dual","run/lock","run/systemd/system","mock"]:
            (self.root/d).mkdir(parents=True,exist_ok=True)
        self.dest=self.root/"usr/local/sbin/socat-manager-dual";self.dest.write_bytes(archive(OLD));self.dest.chmod(0o755)
        launcher=self.root/"usr/local/bin/boos"
        launcher.write_text(OLD.split("cat <<'BOOS_LAUNCHER'\n",1)[1].split("\nBOOS_LAUNCHER",1)[0]+"\n");launcher.chmod(0o755)
        self.cfg=self.root/"etc/bens-socat-dual/relay-ids.v1";self.cfg.write_text("fixture-index")
        self.state=self.root/"etc/bens-socat-dual/21001.json";self.state.write_text("fixture-rule")
        (self.root/"etc/os-release").write_text('ID=debian\nVERSION_ID="13"\nPRETTY_NAME="Fixture Debian"\n')
        for name in ["systemctl","apt-get","ss"]:
            p=self.root/"mock"/name;p.write_text("#!/bin/bash\nexit 91\n");p.chmod(0o755)
        p=self.root/"usr/bin/socat";p.write_text("#!/bin/bash\nexit 91\n");p.chmod(0o755)
        self.env=dict(os.environ,PATH=str(self.root/"mock")+":"+str(self.root/"usr/local/bin")+":"+os.environ["PATH"])
    def invoke(self,src,mode):
        # Redirect host-specific installer paths, not the embedded launcher bytes.
        start=src.index("cat <<'BOOS_LAUNCHER'\n");end=src.index("\nBOOS_LAUNCHER",start)
        pre,launch,post=src[:start],src[start:end],src[end:]
        def fixture(s):
            for prefix in ["/usr/local/sbin","/usr/local/bin","/usr/bin/socat","/etc/bens-socat-dual","/var/backups/bens-socat-dual","/run/lock","/run/systemd/system","/etc/os-release"]:
                s=s.replace(prefix,str(self.root)+prefix)
            return s.replace('[[ $EUID -eq 0 ]]','[[ 0 -eq 0 ]]')
        script=self.root/"installer.sh";script.write_text(fixture(pre)+launch+fixture(post))
        return subprocess.run(["bash",str(script),mode],text=True,capture_output=True,env=self.env,timeout=20)
    def unchanged(self):
        self.assertEqual(self.cfg.read_text(),"fixture-index");self.assertEqual(self.state.read_text(),"fixture-rule")
    def test_real_upgrade(self):
        r=self.invoke(NEW,"--install");self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertEqual(self.dest.read_bytes(),archive(NEW));self.unchanged()
        backups=list((self.root/"var/backups/bens-socat-dual").glob("installer-*/socat-manager-dual.previous"))
        self.assertEqual(len(backups),1);self.assertEqual(backups[0].read_bytes(),archive(OLD))
        r=self.invoke(NEW,"--install");self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.unchanged()
    def test_dryrun(self):
        r=self.invoke(NEW,"--dry-run");self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertEqual(self.dest.read_bytes(),archive(OLD));self.unchanged()
    def test_corrupted_archive_rejected_before_writes(self):
        marker="base64 -d <<'DUAL_ARCHIVE'\n";a,b=NEW.split(marker,1);b=("A" if b[0]!="A" else "B")+b[1:]
        for mode in ["--verify-archive","--dry-run","--install"]:
            r=self.invoke(a+marker+b,mode);self.assertNotEqual(r.returncode,0)
            self.assertIn("Embedded archive checksum mismatch",r.stderr);self.assertEqual(self.dest.read_bytes(),archive(OLD));self.unchanged()
    def test_rollback_after_publish(self):
        needle='cmp -s "$DEST" <(render) && [[ "$(python3 "$DEST" --version)" == "$INSTALLER_VERSION" ]] || die'
        self.assertEqual(NEW.count(needle),1)
        r=self.invoke(NEW.replace(needle,'false || die',1),"--install")
        self.assertNotEqual(r.returncode,0,r.stdout+r.stderr);self.assertIn("Rollback: previous manager restored",r.stderr)
        self.assertEqual(self.dest.read_bytes(),archive(OLD));self.unchanged()
if __name__=="__main__":unittest.main(verbosity=2)
