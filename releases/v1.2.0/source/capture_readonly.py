#!/usr/bin/env python3
"""Prepare private offline copy; live source read-only ONLY when user explicitly executes.
No systemctl writes, no installs, no network, no service changes.
"""
import argparse, json, os, pathlib, subprocess, sys, shutil
import migration as m
import legacy_manager as legacy

CFG=pathlib.Path("/etc/bens-socat-dual")
UNITS=pathlib.Path("/etc/systemd/system")
def run(*a):
    return subprocess.run(a,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=20).stdout

def collect(label):
    # Refuse missing original fixed index. Does not initialize it.
    idx=m.read(CFG/"relay-ids.v1"); ids=m.index(m.decode(idx))
    rules={};units={};states={}
    for p in sorted(CFG.glob("*.json")):
        raw=m.read(p);r=m.canon_rule(m.decode(raw));port=str(r["port"])
        if p.stem!=port or port not in ids:raise ValueError("index mismatch")
        name=legacy.unit_name(port);path=UNITS/name
        unit=m.read(path)
        if unit!=legacy.render(r).encode():raise ValueError("custom unit")
        out=run("systemctl","show",name,"--property=LoadState,ActiveState,SubState,UnitFileState,FragmentPath,DropInPaths")
        props=dict(line.split("=",1) for line in out.splitlines() if "=" in line)
        if (props.get("LoadState")!="loaded" or props.get("FragmentPath")!=str(path) or props.get("DropInPaths")!="" or props.get("ActiveState") not in m.ACTIVE or props.get("UnitFileState") not in m.STATES):
            raise ValueError("systemd service not fully verified: "+name)
        rules[p.name]=raw;units[name]=unit
        states[port]={"enabled":props["UnitFileState"],"active":props["ActiveState"]}
    if set(units)!={p.name for p in UNITS.glob("bens-socat-dual-*.service")}:
        raise ValueError("unmanaged/orphan dual manager unit")
    ports=set()
    for row in run("ss","-H","-ltn").splitlines():
        fields=row.split()
        if len(fields)<5 or fields[0]!="LISTEN":raise ValueError("unknown ss output")
        port=fields[3].rsplit(":",1)[-1]
        if not port.isdigit() or not 1<=int(port)<=65535:raise ValueError("unknown listening port")
        ports.add(int(port))
    inv={"schema":1,"complete":True,"label":label,"occupied_tcp_ports":sorted(ports),"service_states":states}
    m.parse_inventory(inv)
    return idx,rules,units,inv

def capture(label,out):
    if os.geteuid()!=0:raise ValueError("需要經批准 root 唯讀收集")
    if not m.re.fullmatch(r"[A-Za-z0-9_-]{1,48}",label):raise ValueError("invalid label")
    if out.exists() or out.is_symlink():raise ValueError("output already exists")
    first=collect(label);second=collect(label)
    if first!=second:raise ValueError("snapshot changed during collection; retry when idle")
    idx,rules,units,inv=first
    # only create caller-selected new private output directory; no source changes
    out.mkdir(mode=0o700)
    def w(path,b):
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as f:f.write(b)
    try:
        (out/"config").mkdir(mode=0o700);(out/"units").mkdir(mode=0o700)
        w(out/"config/relay-ids.v1",idx)
        for name,b in rules.items():w(out/"config"/name,b)
        for name,b in units.items():w(out/"units"/name,b)
        w(out/"inventory.json",m.encode(inv))
        m.snapshot(out)
    except Exception:
        shutil.rmtree(out);raise
    print("PRIVATE_SNAPSHOT_CREATED:",out)
    print("Only source reads; contains sensitive destinations. Keep private; encrypt before transfer.")
def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("--capture-readonly",action="store_true",required=True);a.add_argument("--label",required=True);a.add_argument("--out",required=True,type=pathlib.Path);args=a.parse_args()
    capture(args.label,args.out)
if __name__=="__main__":
    try: main()
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as e:print("REFUSED:",e,file=sys.stderr);sys.exit(2)
