#!/usr/bin/env python3
"""Verify the exact release payload and updater manifest; do not deploy."""
import hashlib
import json
from pathlib import Path
import subprocess
ROOT=Path(__file__).resolve().parents[1]
version="1.1.16"
release=ROOT/"releases"/f"v{version}"
payload=(release/"install-dual.sh").read_bytes()
sha=hashlib.sha256(payload).hexdigest()
manifest=json.loads((ROOT/"updates/dual.json").read_text())
assert manifest=={"version":version,"sha256":sha}
assert payload==(ROOT/"install-dual.sh").read_bytes()
assert (release/"install-dual.sh.sha256").read_text()==f"{sha}  install-dual.sh\n"
assert (ROOT/"install-dual.sh.sha256").read_bytes()==(release/"install-dual.sh.sha256").read_bytes()
embedded=payload.decode().split("cat <<'DUAL_SOURCE'\n",1)[1].split("\nDUAL_SOURCE",1)[0]+"\n"
assert embedded.encode()==(ROOT/"socat-manager-dual").read_bytes()
subprocess.run(["bash","-n",str(release/"install-dual.sh")],check=True)
assert subprocess.check_output(["bash",str(release/"install-dual.sh"),"--version"],text=True).strip()==version
print("PASS release payload, manifest, embedded manager, version, checksums and Bash syntax")
