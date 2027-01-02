"""Persistent restore transaction engine, release-candidate development only.

Production adapter is intentionally not reachable from a CLI/menu. Tests run the
same file and journal transaction against isolated paths with a simulated driver.
"""
import contextlib, fcntl, os, pathlib, secrets, stat, subprocess, tempfile, time
import migration as m
import pairing_plan
import legacy_manager as legacy
import capture_readonly as capture
from restore_lab import atomic,syncdir

class JournalError(RuntimeError):pass
class InjectedCrash(BaseException):pass  # tests only: deliberately leaves journal

def absent(path):return not os.path.lexists(path)
def private_dir(path):
    path=pathlib.Path(path)
    st=path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077:
        raise ValueError("journal directory must be private, owned, non-symlink")
    return path
def exact(path,data):
    return not absent(path) and m.read(path)==data
def durable_new(path,data,mode=0o600):
    # Write and fsync a same-directory temporary inode, then link it into
    # place without replacing any existing file. A partial write is never
    # visible at the transaction's destination.
    fd,tmp=tempfile.mkstemp(prefix=".boos-restore-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            os.fchmod(f.fileno(),mode)
            f.write(data);f.flush();os.fsync(f.fileno())
        os.link(tmp,path,follow_symlinks=False)
        syncdir(path.parent)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)
        syncdir(path.parent)

def envelope(doc):
    return m.encode({"document":doc,"sha256":m.digest(m.encode(doc))})
def read_doc(path):
    obj=m.decode(m.read(path))
    if not isinstance(obj,dict) or set(obj)!={"document","sha256"} or obj["sha256"]!=m.digest(m.encode(obj["document"])):raise JournalError("journal checksum mismatch")
    return obj["document"]

class Transaction:
    def __init__(self,cfg,units,journals,lock,driver,planner=m.plan):
        self.planner=planner
        self.cfg=pathlib.Path(cfg);self.units=pathlib.Path(units)
        self.journals=private_dir(journals);self.lock=pathlib.Path(lock);self.driver=driver
        if any(p.is_symlink() or not p.is_dir() for p in (self.cfg,self.units)):raise ValueError("unsafe managed directory")
        self.active=self.journals/"active.json"
        self.idx=self.cfg/"relay-ids.v1"
    @contextlib.contextmanager
    def locked(self):
        fd=os.open(self.lock,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
        with os.fdopen(fd,"wb") as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid():raise ValueError("unsafe lock file")
            try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError("manager already running") from None
            yield
    def paths(self,action):
        p=action["port"]
        return [(self.cfg/f"{p}.json",m.encode(action["rule"]),0o600),
                (self.units/legacy.unit_name(p),legacy.render(action["rule"]).encode(),0o644)]
    def validate_doc(self,d):
        if not isinstance(d,dict) or set(d)!={"schema","id","phase","object","before","index_hex","plan","backup_sha256"} or d["schema"]!=1 or not isinstance(d["id"],str) or not m.re.fullmatch(r"[0-9a-f]{32}",d["id"]) or d["phase"] not in ("PREPARED","APPLYING","COMMITTED","ROLLED_BACK","ROLLBACK_INCOMPLETE"):raise JournalError("invalid journal schema")
        planner=pairing_plan.plan if d["plan"].get("id_policy")==pairing_plan.POLICY else m.plan
        if planner(d["object"],d["before"])!=d["plan"] or d["plan"]["status"]!="DRY_RUN_ONLY":raise JournalError("journal plan mismatch")
        old=bytes.fromhex(d["index_hex"])
        if m.digest(old)!=d["before"]["index_sha256"] or m.index(m.decode(old))!=d["before"]["ids"]:raise JournalError("journal original index mismatch")
        backup=self.journals/(d["id"]+".backup.json")
        if m.digest(m.read(backup))!=d["backup_sha256"]:raise JournalError("backup checksum mismatch")
        return d
    def phase(self,d,phase):
        d=dict(d,phase=phase);atomic(self.active,envelope(d));return d
    def archive(self,d):
        dest=self.journals/(d["id"]+"."+d["phase"].lower()+".json")
        if absent(dest):
            durable_new(dest,envelope(d))
        elif m.read(dest)!=envelope(d):raise JournalError("archive collision")
        if m.read(self.active)!=envelope(d):raise JournalError("active journal changed")
        self.active.unlink();syncdir(self.journals)
    def rollback(self,d):
        d=self.validate_doc(d);new=[a for a in d["plan"]["actions"] if a["action"]=="PREVIEW_NEW"]
        old=bytes.fromhex(d["index_hex"]);candidate=m.encode(d["plan"]["candidate_index"])
        try:
            # Validate everything before any rollback action. Never overwrite unknown files.
            current=m.read(self.idx)
            if current not in (old,candidate):raise JournalError("index modified outside transaction")
            for a in new:
                for path,data,_ in self.paths(a):
                    if not absent(path) and not exact(path,data):raise JournalError("new file modified externally: "+path.name)
            owned=[a for a in new if not absent(self.paths(a)[1][0])]
            if owned:
                self.driver.reload()
                for a in reversed(owned):self.driver.stop_disable(a["rule"],self.paths(a)[1][0])
            if current!=old:atomic(self.idx,old)
            for a in reversed(new):
                for path,data,_ in reversed(self.paths(a)):
                    if not absent(path):
                        if not exact(path,data):raise JournalError("rollback ownership changed")
                        path.unlink();syncdir(path.parent)
            if owned:self.driver.reload()
            if self.driver.snapshot()!=d["before"]:raise JournalError("rollback state differs from original snapshot")
        except BaseException as e:
            self.phase(d,"ROLLBACK_INCOMPLETE")
            raise JournalError("ROLLBACK_INCOMPLETE; retain journal; manual review") from e
        self.archive(self.phase(d,"ROLLED_BACK"))
    def recover(self):
        with self.locked():
            if absent(self.active):return "NO_PENDING"
            d=self.validate_doc(read_doc(self.active))
            if d["phase"] in ("COMMITTED","ROLLED_BACK"):
                self.archive(d);return d["phase"]
            if d["phase"]=="ROLLBACK_INCOMPLETE":raise JournalError("manual review required")
            self.rollback(d);return "ROLLED_BACK"
    def apply(self,obj,expected,confirmed=False,checkpoint=lambda stage:None):
        if not confirmed:raise ValueError("explicit restore authorization required")
        with self.locked():
            if not absent(self.active):raise JournalError("pending journal; recover first")
            before=self.driver.snapshot()
            if before!=expected:raise ValueError("target changed since preview")
            plan=self.planner(obj,before)
            if plan["status"]!="DRY_RUN_ONLY":raise ValueError("BLOCKED: conflicting index/port")
            new=[a for a in plan["actions"] if a["action"]=="PREVIEW_NEW"]
            for a in new:
                for path,_,_ in self.paths(a):
                    if not absent(path):raise ValueError("existing path")
                self.driver.preflight(a["rule"])
            old=m.read(self.idx)
            if m.digest(old)!=before["index_sha256"]:raise ValueError("index changed")
            files={"relay-ids.v1":old.hex()}
            for p,r in before["rules"].items():
                c=m.read(self.cfg/f"{p}.json");u=m.read(self.units/legacy.unit_name(p))
                if m.digest(c)!=r["config_sha256"] or m.digest(u)!=r["unit_sha256"]:raise ValueError("target files changed")
                files["config/"+p+".json"]=c.hex();files["units/"+legacy.unit_name(p)]=u.hex()
            if self.driver.snapshot()!=before:raise ValueError("target changed during preflight")
            tid=secrets.token_hex(16)
            backup=envelope({"snapshot":before,"files_hex":files})
            if len(backup)>m.LIMIT:raise ValueError("backup too large")
            d={"schema":1,"id":tid,"phase":"PREPARED","object":obj,"before":before,"index_hex":old.hex(),"plan":plan,"backup_sha256":m.digest(backup)}
            if len(envelope(d))>m.LIMIT:raise ValueError("journal too large")
            durable_new(self.journals/(tid+".backup.json"),backup)
            durable_new(self.active,envelope(d))
            try:
                checkpoint("prepared")
                d=self.phase(d,"APPLYING")
                for a in new:
                    for path,data,mode in self.paths(a):
                        durable_new(path,data,mode);checkpoint("file:"+path.name)
                candidate=m.encode(plan["candidate_index"])
                if m.decode(old)!=plan["candidate_index"]:
                    if m.read(self.idx)!=old:raise JournalError("index changed during restore")
                    atomic(self.idx,candidate);checkpoint("index")
                if new:self.driver.reload();checkpoint("reload")
                for a in new:
                    self.driver.apply_state(a["rule"],self.paths(a)[1][0],a["desired_autostart_after_separate_approval"],a["source_runtime_state"])
                    checkpoint("state:"+str(a["port"]))
                after=self.driver.snapshot()
                if after["ids"]!=plan["candidate_index"]["ports"]:raise JournalError("IDs verification failed")
                for p,r in before["rules"].items():
                    if after["rules"].get(p)!=r:raise JournalError("existing rule changed")
                for a in new:
                    p=str(a["port"]);row=after["rules"].get(p)
                    if not row or row["rule"]!=a["rule"] or row["id"]!=a["id"] or row["state"]!={"enabled":a["desired_autostart_after_separate_approval"],"active":a["source_runtime_state"]}:raise JournalError("restore verification failed")
                checkpoint("verified")
                d=self.phase(d,"COMMITTED");checkpoint("committed")
            except InjectedCrash:raise
            except BaseException as e:
                # If commit marker was durably written, never roll back a committed transaction.
                durable=self.validate_doc(read_doc(self.active))
                if durable["phase"]=="COMMITTED":raise JournalError("committed; recover/archive") from e
                self.rollback(durable);raise JournalError("ROLLED_BACK") from e
            self.archive(d)
            return {"status":"RESTORE_TRANSACTION_COMMITTED","new_count":len(new),"selected_ids":plan["selected_ids"],"transaction":tid}

class SystemdCandidate:
    """Actual service adapter source; deliberately not callable by RC UI."""
    def __init__(self,release_authorized=False):
        if not release_authorized:raise ValueError("LIVE ADAPTER DISABLED IN RC")
    def snapshot(self):
        with tempfile.TemporaryDirectory(prefix="boos-transaction-readonly-") as tmp:
            p=pathlib.Path(tmp)/"snapshot";capture.capture("TARGET",p);return m.snapshot(p)
    def preflight(self,rule):
        legacy.pre_add(rule)
        # No preflight upstream connection until separately authorized restore.
    def reload(self):legacy.run("systemctl","daemon-reload")
    def owned(self,rule,path):
        name=legacy.unit_name(rule["port"])
        if path!=legacy.unit_path(rule["port"]) or not exact(path,legacy.render(rule).encode()):raise JournalError("unit ownership mismatch")
        out=legacy.run("systemctl","show",name,"--property=FragmentPath,DropInPaths,LoadState").stdout
        props=dict(l.split("=",1) for l in out.splitlines() if "=" in l)
        if props.get("FragmentPath")!=str(path) or props.get("DropInPaths")!="" or props.get("LoadState")!="loaded":raise JournalError("systemd unit path mismatch")
        return name
    def apply_state(self,rule,path,enabled,active):
        name=self.owned(rule,path)
        if enabled=="enabled":legacy.run("systemctl","enable",name)
        if active=="active":
            legacy.upstream(rule)
            if legacy.occupied(rule["port"]):raise JournalError("port became occupied before start")
            legacy.run("systemctl","start",name)
            for _ in range(8):
                try:
                    legacy.run("systemctl","is-active","--quiet",name);legacy.probe_listener(rule);break
                except (OSError,subprocess.CalledProcessError):time.sleep(1)
            else:raise JournalError("listener verification failed")
    def stop_disable(self,rule,path):
        name=self.owned(rule,path)
        legacy.run("systemctl","stop",name)
        legacy.run("systemctl","disable",name)
        if legacy.run("systemctl","is-active",name,check=False).stdout.strip()!="inactive":raise JournalError("service did not stop")
        if legacy.run("systemctl","is-enabled",name,check=False).stdout.strip()!="disabled":raise JournalError("service did not disable")
