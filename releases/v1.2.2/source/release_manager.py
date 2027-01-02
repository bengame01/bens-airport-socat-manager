#!/usr/bin/env python3
"""Integrated 1.2.0 release candidate; test invocation must be explicit."""
import argparse, contextlib, datetime, fcntl, getpass, hashlib, json, os, pathlib, signal, stat, subprocess, sys
import legacy_manager as legacy
import migration as m
import pairing_plan
import direct_transfer as direct
import capture_readonly as capture
import target_preflight as pre
import target_restore as tested
import restore_transaction as tx
import ip_discovery

VERSION="1.2.2"
LOCK=pre.LOCK
DEST=pre.MANAGER
JOURNAL=legacy.BACKUP/"migration-v1.2"
OLD_JOURNAL=legacy.BACKUP/"rc17-target-restore"

def require_root():
    if os.geteuid()!=0:raise ValueError("請用 root 執行")
    for p in (legacy.CFG,legacy.UNITS,legacy.BACKUP):pre.safe_path(p,"dir")

def pending(path):
    if not os.path.lexists(path):return False
    tx.private_dir(path)
    return os.path.lexists(path/"active.json")

def guard():
    if pending(OLD_JOURNAL):raise tx.JournalError("dev.17 尚有未完交易；先用原測試版 --recover")
    if pending(JOURNAL):raise tx.JournalError("尚有未完還原交易；先用 --recover")

@contextlib.contextmanager
def locked(allow_pending=False):
    require_root()
    fd=os.open(LOCK,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    with os.fdopen(fd,"wb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:
            raise ValueError("不安全 manager lock")
        legacy.acquire_manager_lock(f)
        if not allow_pending:guard()
        yield

def environment():
    require_root()
    # RC can coexist with exact v1.1.16; installed final archive is validated by installer.
    pre.safe_path(DEST,"file")
    if pathlib.Path(sys.argv[0]).resolve()!=DEST and m.digest(m.read(DEST)) not in (pre.EXPECTED,"23b0d22a3ff177fbef89c75daf89a1ed469cf8e06a00cc3b4f905161eeddd577"):
        raise ValueError("RC 只讀驗收只接受已驗證的舊管理器")
    if pathlib.Path("/proc/1/comm").read_text().strip()!="systemd":raise ValueError("systemd required")

def snapshot(label="TARGET"):
    environment()
    snap=direct.live_snapshot(label)
    rows=pre.listener_pids(pre.command("ss","-H","-ltnp").stdout)
    if sorted(rows)!=snap["occupied"]:raise ValueError("監聽狀態變更")
    pre.verify_existing(snap,rows)
    if direct.live_snapshot(label)!=snap:raise ValueError("目標狀態變更")
    return snap

def upstream(rule,active):
    # The same validated legacy network checks; bounded worker works from
    # directory source or the final single-file zipapp.
    module_path=pathlib.Path(legacy.__file__).parent
    if not module_path.is_dir():module_path=pathlib.Path(sys.argv[0]).resolve()
    code="import sys,json;sys.path.insert(0,sys.argv[1]);import legacy_manager as l;r=json.load(sys.stdin);l.check_route(r);l.upstream(r) if sys.argv[2]=='active' else None"
    res=subprocess.run([sys.executable,"-B","-c",code,str(module_path),active],input=m.encode(rule),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=25)
    if res.returncode:raise ValueError("DNS／上游 TCP 檢查失敗，端口 "+str(rule["port"]))

class Driver(tested.TargetDriver):
    def snapshot(self):return snapshot()
    def preflight(self,rule):
        p=rule["port"];name=legacy.unit_name(p)
        if str(p) not in self.states:raise ValueError("out of manifest scope")
        if os.path.lexists(legacy.config(p)) or os.path.lexists(legacy.unit_path(p)):raise ValueError("existing path: "+str(p))
        if pre.props(name,"LoadState",check=False)["LoadState"]!="not-found":raise ValueError("existing systemd unit: "+str(p))
        if tested.port_occupied(p):raise ValueError("occupied TCP port: "+str(p))
        upstream(rule,self.states[str(p)]["active"])
    def owned(self,rule,path):
        p=rule["port"];name=legacy.unit_name(p)
        if str(p) not in self.states or path!=legacy.unit_path(p) or not tx.exact(path,legacy.render(rule).encode()):
            raise tx.JournalError("unit ownership mismatch")
        pre.safe_path(path,"file")
        attrs=pre.props(name,"Id","Names","FragmentPath","DropInPaths","LoadState","NeedDaemonReload")
        if attrs!={"Id":name,"Names":name,"FragmentPath":str(path),"DropInPaths":"","LoadState":"loaded","NeedDaemonReload":"no"}:
            raise tx.JournalError("systemd identity/fragment mismatch: "+name)
        return name

class Transaction(tx.Transaction):
    def __init__(self,obj,planner=m.plan):
        super().__init__(legacy.CFG,legacy.UNITS,JOURNAL,LOCK,Driver(obj),planner=planner)
    @contextlib.contextmanager
    def locked(self):
        with locked(allow_pending=True):
            environment()
            if pending(OLD_JOURNAL):raise tx.JournalError("先恢復 dev.17")
            yield

def create_journal():
    try:JOURNAL.mkdir(mode=0o700)
    except FileExistsError:pass
    tx.private_dir(JOURNAL);tx.syncdir(JOURNAL.parent)

def restore(obj,before,*,write=False,confirm=input,planner=m.plan):
    plan=planner(obj,before);direct.show_plan(plan)
    if plan["status"]!="DRY_RUN_ONLY":raise ValueError("配置／編號／端口有衝突；拒絕覆寫")
    if not write:
        print("RC Dry Run，無正式配置寫入");return None
    if planner is pairing_plan.plan and all(a["action"]=="SKIP_IDENTICAL" for a in plan["actions"]):
        with locked():
            if snapshot()!=before:raise ValueError("目標已改變，請重新預覽")
        print("NO_CHANGE：所有中轉已存在，保留本機固定編號及服務狀態。")
        return {"status":"NO_CHANGE","new_count":0,"selected_ids":plan["selected_ids"]}
    print("將新建中轉及開機自啟（按來源狀態），備份後執行，原機不變。")
    if confirm("按 Enter 確認實際還原；其他內容取消：")!="":return None
    with locked():
        if snapshot()!=before:raise ValueError("目標已改變，請重新預覽")
        create_journal()
    # Transaction obtains the same lock independently and rechecks full snapshot.
    out=Transaction(obj,planner=planner).apply(obj,before,confirmed=True)
    print(json.dumps(out,ensure_ascii=False,indent=2))
    return out

def recover(write):
    if not write:raise ValueError("RC 唯讀，未執行還原恢復")
    require_root()
    if pending(OLD_JOURNAL):raise tx.JournalError("先恢復 dev.17")
    if not pending(JOURNAL):return "NO_PENDING"
    d=tx.read_doc(JOURNAL/"active.json")
    return Transaction(d["object"]).recover()

def backups_root():
    p=legacy.BACKUP/"portable"
    try:p.mkdir(mode=0o700)
    except FileExistsError:pass
    return tx.private_dir(p)

def export():
    with locked():
        source=snapshot("SOURCE")
        p=backups_root()/("boos-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".boos.json")
        sha=m.write_plain(p,m.manifest(source))
        tx.durable_new(pathlib.Path(str(p)+".sha256"),(sha+"\n").encode())
    print("本機私人明文備份：",p)
    return p

def read_backup():
    raw=input("備份路徑（Enter 使用最新本機備份）：").strip()
    if raw:p=pathlib.Path(raw)
    else:
        root=tx.private_dir(legacy.BACKUP/"portable")
        candidates=sorted(root.glob("*.boos.json"),reverse=True)
        if not candidates:raise ValueError("未有本機備份")
        p=candidates[0]
    data=m.read(p)
    side=pathlib.Path(str(p)+".sha256")
    sha=m.read(side,256).decode().strip() if os.path.lexists(side) else input("備份 SHA256：").strip()
    return m.decrypt(data,m.password(),sha) if data.startswith(m.MAGIC) else m.read_plain(data,sha)

def send(selected):
    with locked():source=snapshot("SOURCE")
    ids=None
    if selected:
        for port,row in sorted(source["rules"].items(),key=lambda x:x[1]["id"]):
            print(f'{row["id"]}. TCP {port}')
        ids=m.ids_text(input("固定編號（逗號分隔）：").strip());m.select_ids(source,ids)
    code=getpass.getpass("一次性配對碼：")
    addr,p,_,_=direct.parse_pair(code)
    print("配對接收機：",addr,p)
    # Operator explicitly selected send, pasted a valid out-of-band code.
    direct.show_receipt(direct.sender(code,source,ids,confirmed=True))

def receive(write):
    addr,origin=ip_discovery.discover()
    if not addr:raise ValueError("未能自動取得接收 IP；未開啟臨時服務")
    print("配對入口：",addr,origin,"TCP",direct.PORT)
    received=[]
    def load():
        with locked():return snapshot()
    direct.receiver("::" if ":" in addr else "0.0.0.0",addr,direct.PORT,load,direct.ready,direct.show_plan,
                    on_manifest=lambda obj,before,plan:received.append((obj,before)),planner=pairing_plan.plan)
    if len(received)!=1:raise ValueError("未有有效配對")
    restore(*received[0],write=write,planner=pairing_plan.plan)

def legacy_action(choice,write):
    with locked():
        if choice=="2":legacy.list_rules(persist=False);return
        if choice=="1":
            if not write:print("RC 唯讀，未新增");return
            legacy.create_relay_interactive();return
        rows=legacy.list_rules(persist=write)
        if not rows:return
        selected=input("固定編號（0 或 Enter 取消）：").strip()
        if selected in ("","0"):return
        if not selected.isdigit() or len(selected)>9 or int(selected) not in rows:raise ValueError("無效編號")
        target=rows[int(selected)]
        if choice!="3" and not write:print("RC 唯讀，未修改");return
        legacy.act(target["port"],{"3":"status","4":"start","5":"stop","6":"restart","7":"delete","8":"delete_nobackup"}[choice],expected=target)

def upgrade(candidate,message):
    # Only installed candidate can invoke updater; zipapp path is the actual executable.
    with locked():
        if pathlib.Path(sys.argv[0]).resolve()!=DEST:raise ValueError("RC 不會執行正式升級")
        previous_file,previous_version=legacy.__file__,legacy.VERSION
        try:
            legacy.__file__=str(DEST);legacy.VERSION=VERSION
            return legacy.upgrade(candidate,message)
        finally:legacy.__file__,legacy.VERSION=previous_file,previous_version

LABELS=("新增中轉","查看中轉列表","端口及服務狀態","啟動中轉","停止中轉","重啟中轉","刪除中轉（先備份）","刪除中轉（唔要備份）","備份全部中轉（本機明文）","還原備份","配對傳送全部","配對傳送指定編號","接收中轉配置／還原")
def menu(write):
    while True:
        print("\nBOOS | Socat SSH Manager v"+VERSION+("（正式版）" if write else "（RC 唯讀／Dry Run）"))
        for i,s in zip((*range(1,9),*range(10,15)),LABELS):print(f"{i}. {s}")
        print("0. 返回選單\n00. 退出")
        choice=input("請選擇：").strip()
        try:
            if choice=="0":return
            if choice=="00":raise SystemExit(90 if os.environ.get("BOOS_TOOLKIT_NAV")=="1" else 0)
            if choice in tuple(str(i) for i in range(1,9)):legacy_action(choice,write)
            elif choice=="10":export() if write else print("RC 唯讀；未建立備份")
            elif choice=="11":
                obj=read_backup()
                with locked():before=snapshot()
                restore(obj,before,write=write)
            elif choice in ("12","13"):send(choice=="13")
            elif choice=="14":receive(write)
            else:print("無效選項")
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError,EOFError) as e:print("REFUSED:",e)

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--version",action="version",version=VERSION)
    a.add_argument("--list",action="store_true")
    a.add_argument("--dry-run",nargs=5)
    a.add_argument("--no-auto-update",action="store_true")
    a.add_argument("--recover",action="store_true")
    a.add_argument("--rc-readonly",action="store_true")
    args=a.parse_args()
    if args.dry_run:print(legacy.render(legacy.rule(*args.dry_run)));return
    # A separate RC executable is always read-only for production changes.
    installed=pathlib.Path(sys.argv[0]).resolve()==DEST
    write=installed and not args.rc_readonly
    require_root()
    if args.recover:print(recover(write));return
    with locked():
        if args.list:legacy.list_rules(persist=False);return
        if write:legacy.sync_ids([r["port"] for r in legacy.verified_rules()],persist=True)
    legacy.configure_interactive_signals()
    # Preserve old automatic upgrade behavior only for genuinely installed release.
    if write and not args.no_auto_update:
        with locked():
            old=legacy.VERSION
            try:legacy.VERSION=VERSION;candidate,msg=legacy.check_update()
            finally:legacy.VERSION=old
        if candidate:
            print(f"發現新版本 {candidate[0]}，正在自動升級……")
            if upgrade(candidate,f"自動升級至 {candidate[0]}"):
                os.execv(sys.executable,[sys.executable,str(DEST),"--no-auto-update"])
            print("自動升級未完成；保留舊版，重新開啟 boos socat 可重試")
        else:
            print(msg.replace("（可選 9 重試）","（重新開啟 boos socat 可重試）"))
    menu(write)
if __name__=="__main__":
    try:main()
    except KeyboardInterrupt:print("\n已退出")
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError,EOFError) as e:print("REFUSED:",e,file=sys.stderr);sys.exit(2)
