#!/usr/bin/env python3
"""Read-only target acceptance. No production apply entry point."""
import argparse, contextlib, fcntl, json, os, pathlib, re, shutil, stat, subprocess, sys
import capture_readonly as capture
import direct_transfer as transfer
import ip_discovery
import legacy_manager as legacy
import migration as m

LOCK=pathlib.Path("/run/lock/bens-socat-dual.lock")
MANAGER=pathlib.Path("/usr/local/sbin/socat-manager-dual")
# Only check the installed v1.1.16 binary against the exact reviewed legacy source.
EXPECTED="75625d442ea10bf4a9be0d12166968bc12715a52b8bc3678dda6e47e1d8426b7"

def command(*args,check=True,timeout=20):
    return subprocess.run(args,check=check,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=timeout)

def safe_path(path,kind):
    s=path.lstat()
    wanted=stat.S_ISDIR if kind=="dir" else stat.S_ISREG
    if not wanted(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022:
        raise ValueError("unsafe installed path: "+path.name)
    return s

@contextlib.contextmanager
def manager_idle():
    # Existing lock only: never create or truncate it.
    fd=os.open(LOCK,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:
            raise ValueError("unsafe manager lock")
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError("請先退出正式 boos socat 選單，再執行檢查") from None
        yield

def props(unit,*names,check=True):
    p=command("systemctl","show",unit,"--property="+",".join(names),check=check)
    out=dict(line.split("=",1) for line in p.stdout.splitlines() if "=" in line)
    if any(k not in out for k in names):raise ValueError("systemd 資料不完整: "+unit)
    return out

def listener_pids(output):
    ports={}
    for row in output.splitlines():
        fields=row.split(None,5)
        if len(fields)<5 or fields[0]!="LISTEN":raise ValueError("unrecognized ss output")
        p=fields[3].rsplit(":",1)[-1]
        if not p.isdigit() or not 1<=int(p)<=65535:raise ValueError("unrecognized listener port")
        ids={int(x) for x in re.findall(r"\bpid=(\d+)",fields[5] if len(fields)>5 else "")}
        ports.setdefault(int(p),[]).append(ids)
    return ports

def verify_existing(snap,rows):
    for p,r in snap["rules"].items():
        unit=legacy.unit_name(p)
        x=props(unit,"MainPID","NeedDaemonReload","ActiveState","UnitFileState")
        if x["NeedDaemonReload"]!="no" or x["ActiveState"]!=r["state"]["active"] or x["UnitFileState"]!=r["state"]["enabled"]:
            raise ValueError("unit state/reload mismatch: "+unit)
        if not x["MainPID"].isdigit():raise ValueError("PID invalid")
        pid=int(x["MainPID"]); listeners=rows.get(int(p),[])
        if r["state"]["active"]=="active":
            # Existing listeners must include the systemd MainPID, with no
            # unidentified sockets. No TCP probe or connection to customers.
            if pid<=0 or not listeners or any(pid not in ids for ids in listeners):
                raise ValueError("listener ownership not verified: "+unit)
            if not os.path.samefile("/proc/"+str(pid)+"/exe","/usr/bin/socat"):
                raise ValueError("MainPID executable not socat: "+unit)
        elif pid!=0 or listeners:raise ValueError("inactive service still has a listener: "+unit)

def environment():
    if os.geteuid()!=0:raise ValueError("run on target VPS as root")
    if pathlib.Path("/proc/1/comm").read_text().strip()!="systemd":raise ValueError("PID 1 is not systemd")
    for name in ("ss","systemctl","ip","socat"):
        if not shutil.which(name):raise ValueError("missing dependency: "+name)
    if not os.access("/usr/bin/socat",os.X_OK):raise ValueError("missing /usr/bin/socat")
    for path in (capture.CFG,capture.UNITS,legacy.BACKUP):safe_path(path,"dir")
    safe_path(MANAGER,"file")
    if m.digest(m.read(MANAGER))!=EXPECTED:raise ValueError("installed manager differs from reviewed v1.1.16")
    safe_path(capture.CFG/"relay-ids.v1","file")
    for p in capture.CFG.glob("*.json"):safe_path(p,"file")
    for p in capture.UNITS.glob("bens-socat-dual-*.service"):safe_path(p,"file")
    # Capacity is a preliminary check, not a substitute for apply-time allocation.
    for path in (capture.CFG,capture.UNITS,legacy.BACKUP):
        if shutil.disk_usage(path).free < 32*1024*1024:raise ValueError("less than 32 MiB free: "+path.name)

def audit():
    with manager_idle():
        environment()
        snap=transfer.live_snapshot("TARGET")
        rows=listener_pids(command("ss","-H","-ltnp").stdout)
        if sorted(rows)!=snap["occupied"]:raise ValueError("listening ports changed during audit; retry")
        verify_existing(snap,rows)
        if transfer.live_snapshot("TARGET")!=snap:raise ValueError("configuration changed during audit; retry")
        if transfer.PORT in snap["occupied"]:raise ValueError("pairing TCP port already occupied")
        return snap

def report(snap):
    return {"status":"TARGET_READONLY_PREFLIGHT_PASS","manager_version":"1.1.16",
            "manager_sha256":EXPECTED,"managed_count":len(snap["rules"]),
            "reserved_id_count":len(snap["ids"]),"occupied_tcp_count":len(snap["occupied"]),
            "existing_listener_ownership":"PASS","pairing_port":transfer.PORT,
            "pairing_port_free":True,"production_applied":False,
            "production_ready":False,"firewall_or_upstream_verified":False}

def check_plan(obj,expected):
    # Only list/conflict checks; no DNS or upstream connection, no writes.
    with manager_idle():
        environment()
        fresh=transfer.live_snapshot("TARGET")
        if fresh!=expected:raise ValueError("target changed after pairing; re-pair")
        plan=m.plan(obj,fresh)
        conflicts=list(plan["conflicts"])
        for a in plan["actions"]:
            if a["action"]!="PREVIEW_NEW":continue
            p=a["port"];unit=legacy.unit_name(p)
            if os.path.lexists(legacy.config(p)) or os.path.lexists(legacy.unit_path(p)):
                conflicts.append("existing target path: "+str(p));continue
            x=props(unit,"LoadState",check=False)
            if x["LoadState"]!="not-found":conflicts.append("existing or unknown systemd unit: "+str(p))
        if transfer.live_snapshot("TARGET")!=fresh:raise ValueError("target changed during preflight")
        return {"status":"TARGET_PAIRED_PREFLIGHT_PASS" if not conflicts else "TARGET_PAIRED_PREFLIGHT_BLOCKED",
                "selected_count":len(plan["selected_ids"]),
                "new_count":sum(a["action"]=="PREVIEW_NEW" for a in plan["actions"]),
                "identical_count":sum(a["action"]=="SKIP_IDENTICAL" for a in plan["actions"]),
                "conflict_count":len(conflicts),"selected_ids":plan["selected_ids"],"conflicts":conflicts,
                "index_sha256":fresh["index_sha256"],"manifest_sha256":m.digest(m.encode(obj)),
                "production_applied":False,"production_ready":False,
                "dns_upstream_firewall_verified":False}

def receive(snap):
    addr,source=ip_discovery.discover()
    if not addr:raise ValueError("未能自動取得唯一公網 IP，未開啟接收")
    print("公網 IP：",addr,"("+source+")")
    print("只臨時開啟配對接收（5 分鐘）；不修改設定、防火牆或啟動正式中轉。",flush=True)
    received=[]
    def load():
        current=audit()
        if current!=snap:raise ValueError("target changed since initial preflight")
        return current
    # Existing protocol closes its listener before fresh snapshot. The callback
    # retains the validated manifest only in memory; no local export is created.
    transfer.receiver("::" if ":" in addr else "0.0.0.0",addr,transfer.PORT,load,
                      transfer.ready,transfer.show_plan,on_manifest=lambda obj,target,plan:received.append((obj,target)))
    if len(received)!=1:raise ValueError("no validated manifest")
    return check_plan(*received[0])

def main():
    a=argparse.ArgumentParser(description=__doc__)
    group=a.add_mutually_exclusive_group(required=True)
    group.add_argument("--run",action="store_true",help="local audit only")
    group.add_argument("--receive",action="store_true",help="audit, pair once, inspect incoming plan")
    args=a.parse_args()
    snap=audit()
    print(json.dumps(report(snap),ensure_ascii=False,indent=2),flush=True)
    if args.receive:
        result=receive(snap)
        print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
        if result["conflict_count"]:return 2
    return 0

if __name__=="__main__":
    try:sys.exit(main())
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError,KeyError,TypeError,EOFError) as e:
        # Avoid dumping source destinations or credentials in a screenshot.
        print("TARGET_PREFLIGHT_REFUSED:",str(e),file=sys.stderr);sys.exit(2)
    except KeyboardInterrupt:
        print("已退出；臨時接收已關閉",file=sys.stderr);sys.exit(130)
