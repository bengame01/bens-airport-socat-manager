#!/usr/bin/env python3
"""Verify v1.2.0 release consistency without installation."""
import base64,hashlib,io,json,pathlib,subprocess,zipfile
root=pathlib.Path(__file__).resolve().parents[1]
release=root/"releases/v1.2.0"
data=(release/"install-dual.sh").read_bytes()
sha=hashlib.sha256(data).hexdigest()
assert data==(root/"install-dual.sh").read_bytes()
assert json.loads((root/"updates/dual.json").read_text())=={"version":"1.2.0","sha256":sha}
for f in (root/"install-dual.sh.sha256",release/"install-dual.sh.sha256"):
    assert f.read_text()==sha+"  install-dual.sh\n"
embedded=base64.b64decode(data.split(b"base64 -d <<'DUAL_ARCHIVE'\n",1)[1].split(b"\nDUAL_ARCHIVE",1)[0])
assert hashlib.sha256(embedded).hexdigest()=="67d5168b4efc6e5e4de5b3672517e0fe970b285a313ab62398e6b70e417de769"
with zipfile.ZipFile(io.BytesIO(embedded)) as z:
    expected={p.name:p.read_bytes() for p in (release/"source").glob("*.py")}
    assert sorted(z.namelist())==sorted(expected)
    for n,b in expected.items():
        assert z.read(n)==b
        compile(b,n,"exec")
subprocess.run(["bash","-n",str(release/"install-dual.sh")],check=True)
assert subprocess.check_output(["bash",str(release/"install-dual.sh"),"--version"],text=True).strip()=="1.2.0"
print("PASS: v1.2.0 installer / source / SHA256 / version")
