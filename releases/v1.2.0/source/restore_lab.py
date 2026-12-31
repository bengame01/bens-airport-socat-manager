"""RC1 isolated restore transaction. No live systemd, /etc or /var writes.

Only accepts Lab instances made from the packaged synthetic fixture; live
activation is deliberately absent pending real isolated VM and release approval.
"""
import fcntl, os, pathlib, shutil, tempfile
import migration as m
import legacy_manager as legacy

FIXTURE=pathlib.Path(__file__).resolve().parent/"examples"/"NEW-VPS-DEMO"
SOURCE=pathlib.Path(__file__).resolve().parent/"examples"/"JP-CBN-DEMO"

def syncdir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def exclusive(path,data,mode=0o600):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True);raise
    syncdir(path.parent)

def atomic(path,data):
    fd,tmp=tempfile.mkstemp(prefix=".rc-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path);syncdir(path.parent)
    finally:pathlib.Path(tmp).unlink(missing_ok=True)

class Lab:
    """Creates a private disposable target, not a caller-selected system path."""
    def __init__(self):
        self._tmp=tempfile.TemporaryDirectory(prefix="boos-rc9-lab-")
        self.root=pathlib.Path(self._tmp.name)
        self.target=self.root/"target"
        self.backups=self.root/"backups"
        shutil.copytree(FIXTURE,self.target)
        self.backups.mkdir(mode=0o700)
        self.lock=self.root/"restore.lock"
        self.blocked=False
    def __enter__(self):return self
    def __exit__(self,*_):self._tmp.cleanup()
    def snapshot(self):return m.snapshot(self.target)
    def files(self):
        return {p.relative_to(self.target).as_posix():m.read(p) for p in sorted(self.target.rglob("*")) if p.is_file()}
    def backup(self,before):
        snap=pathlib.Path(tempfile.mkdtemp(prefix="before-",dir=self.backups))
        for name,data in before.items():
            p=snap/name;p.parent.mkdir(mode=0o700,parents=True,exist_ok=True);exclusive(p,data)
        exclusive(snap/"SHA256SUMS","".join(f"{m.digest(data)}  {name}\n" for name,data in before.items()).encode())
        return snap
    def apply(self,obj,expected,confirmed=False,fail_at=None):
        if not confirmed:raise ValueError("Need explicit LAB operation selection")
        if self.blocked:raise ValueError("Previous rollback incomplete; lab blocked")
        selected=m.validate_manifest(obj)["selected_ids"]
        if obj!=m.manifest(m.snapshot(SOURCE),selected):raise ValueError("LAB only accepts the bundled synthetic source fixture")
        with open(self.lock,"a") as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError("另一還原交易運行中") from None
            snap=self.snapshot()
            if snap!=expected:raise ValueError("目標在預覽後變更")
            plan=m.plan(obj,snap)
            if plan["status"]!="DRY_RUN_ONLY":raise ValueError("BLOCKED: conflict")
            new=[a for a in plan["actions"] if a["action"]=="PREVIEW_NEW"]
            before=self.files()
            backup=self.backup(before)
            created={}
            replaced={}
            stage=0
            def checkpoint():
                nonlocal stage
                stage+=1
                if fail_at==stage:raise OSError("Injected isolated failure")
            def create(p,b):
                # Register ownership before allocating; exclusive writes reject existing files.
                if os.path.lexists(p):raise ValueError("檔案已存在，拒絕覆蓋")
                try:exclusive(p,b)
                except BaseException:
                    if p.is_file() and not p.is_symlink() and m.read(p)==b:created[p]=b
                    raise
                created[p]=b;checkpoint()
            def replace(p,b):
                old=before[p.relative_to(self.target).as_posix()]
                if m.read(p)!=old:raise ValueError("檔案在預覽後變更")
                replaced[p]=(old,b)
                atomic(p,b);checkpoint()
            try:
                for a in new:
                    rule=a["rule"];port=str(a["port"])
                    create(self.target/"config"/(port+".json"),m.encode(rule))
                    create(self.target/"units"/legacy.unit_name(port),legacy.render(rule).encode())
                idx=self.target/"config"/"relay-ids.v1"
                candidate=m.encode(plan["candidate_index"])
                if m.decode(m.read(idx))!=plan["candidate_index"]:replace(idx,candidate)
                # Simulated service backend: records source enabled/active intent.
                invp=self.target/"inventory.json";inv=m.decode(m.read(invp))
                for a in new:
                    port=str(a["port"])
                    inv["service_states"][port]={"enabled":a["desired_autostart_after_separate_approval"],"active":a["source_runtime_state"]}
                    if a["source_runtime_state"]=="active":inv["occupied_tcp_ports"].append(int(port))
                inv["occupied_tcp_ports"]=sorted(set(inv["occupied_tcp_ports"]))
                if new:replace(invp,m.encode(inv))
                after=self.snapshot()
                if after["ids"]!=plan["candidate_index"]["ports"]:raise ValueError("Index verification failed")
                for a in new:
                    port=str(a["port"]);row=after["rules"][port]
                    if row["id"]!=a["id"] or row["rule"]!=a["rule"] or row["state"]!=inv["service_states"][port]:raise ValueError("Rule verification failed")
                for p,r in snap["rules"].items():
                    if after["rules"].get(p)!=r:raise ValueError("Existing rule changed")
                checkpoint()
                return {"status":"LAB_RESTORED","new_count":len(new),"existing_count":len(plan["actions"])-len(new),"simulated":True,"production_applied":False,"backup":str(backup),"selected_ids":plan["selected_ids"]}
            except BaseException as exc:
                try:
                    for p,(old,newbytes) in reversed(list(replaced.items())):
                        now=m.read(p)
                        if now==newbytes:atomic(p,old)
                        elif now!=old:raise ValueError("Rollback refused: replaced file changed externally")
                    for p,b in reversed(list(created.items())):
                        if m.read(p)!=b:raise ValueError("Rollback refused: new file changed externally")
                        p.unlink();syncdir(p.parent)
                    if self.files()!=before:raise ValueError("Rollback verification failed")
                except BaseException as rb:
                    self.blocked=True
                    raise RuntimeError("LAB_ROLLBACK_INCOMPLETE; backup="+str(backup)) from rb
                raise RuntimeError("LAB_ROLLED_BACK; backup="+str(backup)) from exc
