#!/usr/bin/env python3
"""Explicitly scoped dev.17 target-only live acceptance. Not the release manager."""
import argparse, contextlib, json, os, pathlib, re, socket, subprocess, sys, time
import direct_transfer as transfer
import ip_discovery
import legacy_manager as legacy
import migration as m
import target_preflight as pre
import restore_transaction as tx

# The public test installer contains no real machine identity, ports or hashes.
# The operator supplies the approved scope on the actual target command line.
TARGET_IP=None
TARGET_HOST=None
EXPECTED_PORTS={}
EXPECTED_MANIFEST=None
EXPECTED_INDEX=None
JOURNALS=legacy.BACKUP/"rc17-target-restore"

def configure_scope(doc):
    global TARGET_IP,TARGET_HOST,EXPECTED_PORTS,EXPECTED_MANIFEST,EXPECTED_INDEX
    if not isinstance(doc,dict) or set(doc)!={"ip","host","ports","manifest_sha256","index_sha256"}:
        raise ValueError("invalid authorization scope")
    if not isinstance(doc["ip"],str) or ip_discovery.public_ip(doc["ip"],4)!=doc["ip"]:
        raise ValueError("approved public IPv4 required")
    if not isinstance(doc["host"],str) or not re.fullmatch(r"[A-Za-z0-9-]{1,63}",doc["host"]):
        raise ValueError("invalid hostname")
    ports=doc["ports"]
    if not isinstance(ports,list) or len(ports)!=7 or len(set(ports))!=7 or any(type(p)is not int or not 1024<=p<=65535 or p==transfer.PORT for p in ports):
        raise ValueError("exactly seven distinct relay ports required")
    for k in ("manifest_sha256","index_sha256"):
        if not isinstance(doc[k],str) or not re.fullmatch(r"[0-9a-f]{64}",doc[k]):
            raise ValueError("approved SHA256 required")
    TARGET_IP=doc["ip"];TARGET_HOST=doc["host"]
    EXPECTED_PORTS={str(p):i for i,p in enumerate(ports,1)}
    EXPECTED_MANIFEST=doc["manifest_sha256"];EXPECTED_INDEX=doc["index_sha256"]

def scope_document():
    return {"ip":TARGET_IP,"host":TARGET_HOST,"ports":[int(p) for p,i in sorted(EXPECTED_PORTS.items(),key=lambda x:x[1])],
            "manifest_sha256":EXPECTED_MANIFEST,"index_sha256":EXPECTED_INDEX}

def save_scope():
    path=JOURNALS/"authorized-scope.json"
    data=tx.envelope(scope_document())
    if os.path.lexists(path):
        pre.safe_path(path,"file")
        if m.read(path)!=data:raise ValueError("previous authorization differs; manual review")
    else:tx.durable_new(path,data)

def load_scope():
    tx.private_dir(JOURNALS)
    path=JOURNALS/"authorized-scope.json"
    pre.safe_path(path,"file")
    configure_scope(tx.read_doc(path))

def assert_target():
    if os.geteuid()!=0:raise ValueError("AWS 香港目標機 root only")
    if not TARGET_IP or not TARGET_HOST or len(EXPECTED_PORTS)!=7:raise ValueError("missing explicit restore scope")
    if socket.gethostname().split(".")[0]!=TARGET_HOST or ip_discovery.aws_public_ipv4()!=TARGET_IP:
        raise ValueError("不符合已批准 AWS 香港主機身份；未進行還原")
    pre.environment()
    pre.safe_path(pre.LOCK,"file")

def scope(obj,before):
    source=m.validate_manifest(obj)
    if source["source"]!="SOURCE" or source["selected_ids"]!=list(range(1,8)):
        raise ValueError("只接受已驗收全部 7 條規則")
    if source["index"]["ports"]!=EXPECTED_PORTS or set(source["rules"])!=set(EXPECTED_PORTS):
        raise ValueError("來源固定編號／端口有變，拒絕還原")
    if m.digest(m.encode(obj))!=EXPECTED_MANIFEST:
        raise ValueError("來源 manifest SHA256 與 dev.16 驗收不同，請重新驗收")
    if before["label"]!="TARGET" or before["ids"] or before["rules"] or before["index_sha256"]!=EXPECTED_INDEX:
        raise ValueError("目標不再是已驗收空白 v1.1.16，拒絕還原")
    plan=m.plan(obj,before)
    if plan["status"]!="DRY_RUN_ONLY" or len(plan["actions"])!=7 or any(a["action"]!="PREVIEW_NEW" for a in plan["actions"]):
        raise ValueError("目標存在端口或固定編號衝突")
    return plan

def pending():
    if not os.path.lexists(JOURNALS):return False
    tx.private_dir(JOURNALS)
    return os.path.lexists(JOURNALS/"active.json")

def prepare_journals():
    pre.safe_path(legacy.BACKUP,"dir")
    try:JOURNALS.mkdir(mode=0o700)
    except FileExistsError:pass
    tx.private_dir(JOURNALS)
    tx.syncdir(JOURNALS.parent)

def ctl(*args,check=True,timeout=35):
    return pre.command("systemctl",*args,check=check,timeout=timeout)

def port_occupied(p):
    return bool(pre.command("ss","-H","-ltn","sport","=",f":{p}").stdout.strip())

def check_upstream(rule,active):
    # Bounded separate child; normal DNS + actual TCP to configured upstream
    # only for active rules. Never sends application payload.
    code="""import json,sys,legacy_manager as l
r=json.load(sys.stdin)
l.check_route(r)
if sys.argv[1]=='active': l.upstream(r)
"""
    res=subprocess.run([sys.executable,"-B","-c",code,active],
                       cwd=str(pathlib.Path(__file__).resolve().parent),input=m.encode(rule),
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=25)
    if res.returncode:raise ValueError("DNS／上游 TCP 檢查失敗，端口 "+str(rule["port"]))

class TargetDriver(tx.SystemdCandidate):
    def __init__(self,obj):
        super().__init__(release_authorized=True)
        self.states={p:r["state"] for p,r in m.validate_manifest(obj)["rules"].items()}
    def snapshot(self):
        pre.environment()
        snap=transfer.live_snapshot("TARGET")
        rows=pre.listener_pids(pre.command("ss","-H","-ltnp").stdout)
        if sorted(rows)!=snap["occupied"]:raise ValueError("監聽狀態變更")
        pre.verify_existing(snap,rows)
        if transfer.live_snapshot("TARGET")!=snap:raise ValueError("目標狀態變更")
        return snap
    def preflight(self,rule):
        p=rule["port"];name=legacy.unit_name(p)
        if p not in map(int,EXPECTED_PORTS):raise ValueError("out of scope")
        if os.path.lexists(legacy.config(p)) or os.path.lexists(legacy.unit_path(p)):
            raise ValueError("existing path: "+str(p))
        if pre.props(name,"LoadState",check=False)["LoadState"]!="not-found":
            raise ValueError("existing systemd unit: "+str(p))
        if port_occupied(p):raise ValueError("occupied TCP port: "+str(p))
        check_upstream(rule,self.states[str(p)]["active"])
        print("PRECHECK PASS: TCP",p,flush=True)
    def reload(self):ctl("daemon-reload")
    def owned(self,rule,path):
        p=rule["port"];name=legacy.unit_name(p)
        if str(p) not in EXPECTED_PORTS or path!=legacy.unit_path(p) or not tx.exact(path,legacy.render(rule).encode()):
            raise tx.JournalError("unit ownership mismatch")
        pre.safe_path(path,"file")
        x=pre.props(name,"Id","Names","FragmentPath","DropInPaths","LoadState","NeedDaemonReload")
        if x!={"Id":name,"Names":name,"FragmentPath":str(path),"DropInPaths":"","LoadState":"loaded","NeedDaemonReload":"no"}:
            raise tx.JournalError("systemd identity/fragment mismatch: "+name)
        return name
    def apply_state(self,rule,path,enabled,active):
        name=self.owned(rule,path);p=rule["port"]
        if (enabled,active)!=(self.states[str(p)]["enabled"],self.states[str(p)]["active"]):
            raise tx.JournalError("state outside manifest")
        if enabled=="enabled":ctl("enable",name)
        if active=="active":
            if port_occupied(p):raise tx.JournalError("port became occupied")
            ctl("start",name)
            for _ in range(8):
                try:
                    one={"rules":{str(p):{"state":{"active":active,"enabled":enabled}}}}
                    pre.verify_existing(one,pre.listener_pids(pre.command("ss","-H","-ltnp").stdout))
                    legacy.probe_listener(rule)
                    break
                except (ValueError,OSError,subprocess.SubprocessError):time.sleep(1)
            else:raise tx.JournalError("listener verification failed: "+str(p))
        else:
            one={"rules":{str(p):{"state":{"active":active,"enabled":enabled}}}}
            pre.verify_existing(one,pre.listener_pids(pre.command("ss","-H","-ltnp").stdout))
        print("RESTORE STATE VERIFIED: TCP",p,active,enabled,flush=True)
    def stop_disable(self,rule,path):
        name=self.owned(rule,path)
        ctl("stop",name);ctl("disable",name)
        x=pre.props(name,"ActiveState","UnitFileState","MainPID")
        if x!={"ActiveState":"inactive","UnitFileState":"disabled","MainPID":"0"}:
            raise tx.JournalError("rollback service state unverified: "+name)

class TargetTransaction(tx.Transaction):
    def __init__(self,obj):
        super().__init__(legacy.CFG,legacy.UNITS,JOURNALS,pre.LOCK,TargetDriver(obj))
    @contextlib.contextmanager
    def locked(self):
        # Existing manager lock only: never recreate or truncate.
        with pre.manager_idle():
            assert_target()
            yield
    def validate_doc(self,d):
        d=super().validate_doc(d)
        scope(d["object"],d["before"])
        return d

def pair(snap):
    received=[]
    def load():
        assert_target()
        current=pre.audit()
        if current!=snap:raise ValueError("target changed since start")
        return current
    print("AWS 香港目標限定；新的配對碼只用一次，5 分鐘有效。",flush=True)
    transfer.receiver("0.0.0.0",TARGET_IP,transfer.PORT,load,transfer.ready,transfer.show_plan,
                      on_manifest=lambda obj,target,plan:received.append((obj,target)))
    if len(received)!=1:raise ValueError("no validated manifest")
    return received[0]

def restore():
    assert_target()
    if pending():raise tx.JournalError("pending journal; use --recover first")
    snap=pre.audit()
    if snap["ids"] or snap["rules"] or snap["index_sha256"]!=EXPECTED_INDEX:
        raise ValueError("目標索引不再是 dev.16 驗收狀態")
    obj,expected=pair(snap)
    plan=scope(obj,expected)
    if pre.check_plan(obj,expected)["conflict_count"]:raise ValueError("systemd unit conflict")
    print("已核對 dev.16 manifest SHA256 與 7 條固定端口。",flush=True)
    print("將備份目標、執行 DNS / 上游 TCP 檢查及真正還原；原機不變。",flush=True)
    # --restore is the explicit operation; selecting it intentionally is the
    # authorization. Ordinary preview and --receive never reach this path.
    prepare_journals()
    save_scope()
    result=TargetTransaction(obj).apply(obj,expected,confirmed=True)
    result.update(status="TARGET_RESTORE_COMMITTED",production_applied=True,
                  source_untouched=True,firewall_or_external_path_verified=False,
                  production_ready=False,backup_location=str(JOURNALS),
                  note="永久服務按來源狀態建立；外網及重啟驗收仍未進行")
    return result

def recover():
    if os.geteuid()!=0:raise ValueError("root only")
    if not pending():return {"status":"NO_PENDING"}
    load_scope()
    assert_target()
    d=tx.read_doc(JOURNALS/"active.json")
    scope(d["object"],d["before"])
    return {"status":TargetTransaction(d["object"]).recover(),"backup_location":str(JOURNALS)}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--restore",action="store_true",help="EXPLICIT actual restore on approved AWS HK target")
    g.add_argument("--recover",action="store_true",help="recover the pending target-only transaction")
    p.add_argument("--target-ip")
    p.add_argument("--target-host")
    p.add_argument("--ports",help="seven approved ports in fixed ID order, comma separated")
    p.add_argument("--manifest-sha256")
    p.add_argument("--index-sha256")
    args=p.parse_args()
    fields=(args.target_ip,args.target_host,args.ports,args.manifest_sha256,args.index_sha256)
    if args.restore:
        if not all(fields):p.error("--restore requires all five approved scope arguments")
        if not re.fullmatch(r"[0-9]{1,5}(,[0-9]{1,5}){6}",args.ports):p.error("invalid --ports")
        configure_scope({"ip":args.target_ip,"host":args.target_host,"ports":[int(x) for x in args.ports.split(",")],
                         "manifest_sha256":args.manifest_sha256,"index_sha256":args.index_sha256})
    elif any(fields):p.error("--recover uses existing private authorization")
    print(json.dumps(restore() if args.restore else recover(),ensure_ascii=False,indent=2))
if __name__=="__main__":
    try:main()
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError,KeyError,TypeError,EOFError) as e:
        print("TARGET_RESTORE_STOPPED:",str(e),file=sys.stderr)
        print("如有 active.json，先執行 --recover；勿開啟正式管理選單或改動設定。",file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("已退出；如有 pending journal，先執行 --recover。",file=sys.stderr)
        sys.exit(130)
