#!/usr/bin/env python3
"""BOOS migration v1.2.0-dev.4. Offline backup and restore planning; no apply."""
import argparse, getpass, hashlib, hmac, json, os, pathlib, re, stat, sys
import legacy_manager as legacy
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.exceptions import InvalidTag

VERSION="1.2.0-dev.4"
MAGIC=b"BOOSMIG1\x00"
LIMIT=8*1024*1024
FIELDS={"port","ingress","host","dest","egress"}
STATES={"enabled","disabled"}
ACTIVE={"active","inactive"}
def digest(x):return hashlib.sha256(x).hexdigest()
def encode(x):return (json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"))+"\n").encode()
def decode(x):return json.loads(x,object_pairs_hook=legacy.unique_json_pairs)
def read(path,limit=LIMIT):
    # Open with O_NOFOLLOW, check regular file and bound read. Parent copy must be trusted.
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_size>limit:raise ValueError("不安全或過大檔案")
        b=f.read(limit+1)
        if len(b)>limit:raise ValueError("檔案太大")
        return b
def port(p):
    if type(p) is not int:raise ValueError("port must be integer")
    return legacy.port(p,1024)
def index(data):
    if not isinstance(data,dict) or set(data)!={"schema","ports"} or type(data["schema"]) is not int or data["schema"]!=1 or not isinstance(data["ports"],dict):
        raise ValueError("固定編號索引格式錯誤")
    ids={}
    for p,n in data["ports"].items():
        if str(legacy.port(p,1024))!=p or type(n) is not int or not 1<=n<=64512:raise ValueError("固定編號錯誤")
        ids[p]=n
    if len(set(ids.values()))!=len(ids) or set(ids.values())!=set(range(1,len(ids)+1)):raise ValueError("編號重複／不連續")
    return ids
def canon_rule(row):
    if not isinstance(row,dict) or set(row)!=FIELDS:raise ValueError("未知規則欄位")
    port(row["port"])
    if type(row["dest"]) is not int or not all(isinstance(row[k],str) for k in ("host","ingress","egress")):raise ValueError("規則類型不正確")
    r=legacy.rule(*(row[k] for k in ("port","ingress","host","dest","egress")))
    if r!=row:raise ValueError("非原版規則格式")
    return r
def parse_inventory(data):
    if not isinstance(data,dict) or set(data)!={"schema","complete","label","occupied_tcp_ports","service_states"} or type(data["schema"]) is not int or data["schema"]!=1 or data["complete"] is not True:
        raise ValueError("需要完整、經人工核實的離線 inventory")
    label=data["label"]
    if not isinstance(label,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}",label):raise ValueError("非法機器標籤")
    ports=data["occupied_tcp_ports"]; states=data["service_states"]
    if not isinstance(ports,list) or any(type(p) is not int or not 1<=p<=65535 for p in ports) or len(set(ports))!=len(ports) or not isinstance(states,dict):
        raise ValueError("inventory 端口格式錯誤")
    for p,s in states.items():
        if str(legacy.port(p,1024))!=p or not isinstance(s,dict) or set(s)!={"enabled","active"} or s["enabled"] not in STATES or s["active"] not in ACTIVE:
            raise ValueError("inventory service 狀態不明確")
        if (s["active"]=="active")!=(int(p) in ports):raise ValueError("活動狀態與監聽端口不一致")
    return label,set(ports),states

def snapshot(root):
    root=pathlib.Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError("需要離線副本目錄")
    cfg=root/"config"; units=root/"units"
    if any(x.is_symlink() or not x.is_dir() for x in (cfg,units)):raise ValueError("缺少 config/units 離線目錄")
    rawidx=read(cfg/"relay-ids.v1"); ids=index(decode(rawidx))
    rawinv=read(root/"inventory.json"); label,occupied,states=parse_inventory(decode(rawinv))
    rules={}
    for path in sorted(cfg.glob("*.json")):
        raw=read(path); r=canon_rule(decode(raw)); p=str(r["port"])
        if path.stem!=p or p not in ids or p not in states:raise ValueError("規則／索引／狀態不一致")
        unit=read(units/legacy.unit_name(p))
        if unit!=legacy.render(r).encode():raise ValueError("自訂 unit 或不一致：拒絕匯出")
        rules[p]={"rule":r,"id":ids[p],"state":states[p],"config_sha256":digest(raw),"unit_sha256":digest(unit)}
    if set(rules)!=set(states):raise ValueError("inventory service states 不完整或有孤立規則")
    expect={legacy.unit_name(p) for p in rules}
    actual={u.name for u in units.glob("bens-socat-dual-*.service")}
    if expect!=actual:raise ValueError("發現未核實或孤立 unit")
    # Unknown managed-looking config files cannot be silently discarded.
    if any(p.name!="relay-ids.v1" and not p.name.endswith(".json") for p in cfg.iterdir()):raise ValueError("未知 config 檔案，請整理離線副本")
    return {"label":label,"ids":ids,"rules":rules,"occupied":sorted(occupied),"index_sha256":digest(rawidx),"inventory_sha256":digest(rawinv)}

def select_ids(snap,ids=None):
    active_ids={r["id"]:p for p,r in snap["rules"].items()}
    if ids is None:return sorted(active_ids)
    if not isinstance(ids,list) or not ids or any(type(i) is not int or i not in active_ids for i in ids) or len(set(ids))!=len(ids):
        raise ValueError("未知、重複或已刪除的中轉編號")
    return sorted(ids)

def manifest(snap,ids=None):
    chosen=select_ids(snap,ids)
    if not chosen:raise ValueError("無中轉可備份")
    rows={p:r for p,r in snap["rules"].items() if r["id"] in chosen}
    payload={"schema":1,"source":snap["label"],"source_index_sha256":snap["index_sha256"],"source_inventory_sha256":snap["inventory_sha256"],
             "index":{"schema":1,"ports":snap["ids"]},"selected_ids":chosen,"rules":rows}
    return {"payload":payload,"payload_sha256":digest(encode(payload))}

def validate_manifest(obj):
    if not isinstance(obj,dict) or set(obj)!={"payload","payload_sha256"}:raise ValueError("備份格式錯誤")
    p=obj["payload"]
    if not isinstance(obj["payload_sha256"],str) or not hmac.compare_digest(obj["payload_sha256"],digest(encode(p))):raise ValueError("內部 SHA256 不符")
    if not isinstance(p,dict) or set(p)!={"schema","source","source_index_sha256","source_inventory_sha256","index","selected_ids","rules"} or type(p["schema"]) is not int or p["schema"]!=1:
        raise ValueError("備份 schema 錯誤")
    if not isinstance(p["source"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}",p["source"]):raise ValueError("機器標籤錯誤")
    for k in ("source_index_sha256","source_inventory_sha256"):
        if not isinstance(p[k],str) or not re.fullmatch(r"[0-9a-f]{64}",p[k]):raise ValueError("hash 格式錯誤")
    ids=index(p["index"])
    if not isinstance(p["rules"],dict) or not p["rules"]:raise ValueError("無可匯入規則")
    seen=[]
    for k,row in p["rules"].items():
        if not isinstance(row,dict) or set(row)!={"rule","id","state","config_sha256","unit_sha256"}:raise ValueError("備份規則格式錯誤")
        rule=canon_rule(row["rule"])
        if str(rule["port"])!=k or k not in ids or type(row["id"]) is not int or row["id"]!=ids[k]:raise ValueError("規則編號不一致")
        st=row["state"]
        if not isinstance(st,dict) or set(st)!={"enabled","active"} or st["enabled"] not in STATES or st["active"] not in ACTIVE:raise ValueError("備份狀態錯誤")
        if row["unit_sha256"]!=digest(legacy.render(rule).encode()) or not isinstance(row["config_sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",row["config_sha256"]):raise ValueError("備份 unit/hash 不符")
        seen.append(row["id"])
    if not isinstance(p["selected_ids"],list) or any(type(i) is not int for i in p["selected_ids"]) or p["selected_ids"]!=sorted(seen):raise ValueError("選取編號不符")
    return p

def key(passphrase,salt):
    if not isinstance(passphrase,str) or len(passphrase)<12 or len(passphrase.encode())>1024:raise ValueError("密碼最少12字元，最多1024 UTF-8 bytes")
    return Scrypt(salt=salt,length=32,n=2**16,r=8,p=1).derive(passphrase.encode())
def encrypt(obj,passphrase):
    validate_manifest(obj); b=encode(obj)
    if len(b)>LIMIT-100:raise ValueError("備份太大")
    salt=os.urandom(16);nonce=os.urandom(12);header=MAGIC+salt+nonce
    return header+AESGCM(key(passphrase,salt)).encrypt(nonce,b,header)
def decrypt(b,passphrase,expected):
    if not isinstance(expected,str) or not re.fullmatch(r"[0-9a-fA-F]{64}",expected) or not hmac.compare_digest(digest(b),expected.lower()):raise ValueError("外部 SHA256 不符")
    if not b.startswith(MAGIC) or len(b)<len(MAGIC)+44 or len(b)>LIMIT:raise ValueError("備份格式錯誤")
    i=len(MAGIC);salt=b[i:i+16];nonce=b[i+16:i+28];header=b[:i+28]
    try:obj=decode(AESGCM(key(passphrase,salt)).decrypt(nonce,b[i+28:],header))
    except InvalidTag:raise ValueError("密碼錯誤或備份被竄改") from None
    validate_manifest(obj);return obj

def write_new(path,b):
    path=pathlib.Path(path)
    if path.suffix!=".boos":raise ValueError("加密備份必須用 .boos")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,"wb") as f:f.write(b);f.flush();os.fsync(f.fileno())
    except Exception:
        path.unlink(missing_ok=True);raise
    return digest(b)

def write_plain(path,obj):
    """Local plaintext export: no password, no overwrite, private permissions."""
    path=pathlib.Path(path)
    if not path.name.endswith(".boos.json"):raise ValueError("明文備份請使用 .boos.json")
    validate_manifest(obj)
    b=encode(obj)
    if len(b)>LIMIT:raise ValueError("備份太大")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,"wb") as f:f.write(b);f.flush();os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True);raise
    return digest(b)

def read_plain(b,expected):
    if not isinstance(expected,str) or not re.fullmatch(r"[0-9a-fA-F]{64}",expected) or not hmac.compare_digest(digest(b),expected.lower()):
        raise ValueError("外部 SHA256 不符")
    if len(b)>LIMIT or b.startswith(MAGIC):raise ValueError("明文備份格式錯誤")
    obj=decode(b);validate_manifest(obj);return obj

def plan(obj,target):
    src=validate_manifest(obj); orig=dict(target["ids"]); merged=dict(orig); reverse={v:k for k,v in orig.items()};conflicts=[];actions=[]
    # Import complete source index even when selecting one rule; never renumber.
    for p,i in src["index"]["ports"].items():
        if p in merged and merged[p]!=i:conflicts.append(f"端口 {p} 固定編號衝突")
        elif i in reverse and reverse[i]!=p:conflicts.append(f"固定編號 {i} 已屬端口 {reverse[i]}")
        else:merged[p]=i;reverse[i]=p
    if not conflicts:
        try:index({"schema":1,"ports":merged})
        except ValueError as e:conflicts.append(str(e))
    for p,row in sorted(src["rules"].items(),key=lambda x:x[1]["id"]):
        existing=target["rules"].get(p)
        if existing:
            if existing["id"]==row["id"] and existing["rule"]==row["rule"] and existing["state"]["enabled"]==row["state"]["enabled"]:
                actions.append({"id":row["id"],"port":int(p),"action":"SKIP_IDENTICAL","target_runtime_state":existing["state"]["active"]})
            else:conflicts.append(f"端口 {p} 現有設定／固定編號／自啟狀態不同，拒絕覆蓋")
        elif int(p) in target["occupied"]:
            conflicts.append(f"端口 {p} 已被其他服務監聽")
        else:
            actions.append({"id":row["id"],"port":int(p),"action":"PREVIEW_NEW","rule":row["rule"],
                "unit_preview":legacy.render(row["rule"]),"desired_autostart_after_separate_approval":row["state"]["enabled"],
                "source_runtime_state":row["state"]["active"],"activation":"NOT_STARTED"})
    return {"version":VERSION,"status":"BLOCKED" if conflicts else "DRY_RUN_ONLY","source":src["source"],"target":target["label"],
            "selected_ids":src["selected_ids"],"conflicts":conflicts,"actions":actions,
            "target_before":{"index_sha256":target["index_sha256"],"inventory_sha256":target["inventory_sha256"],"ports":orig},
            "candidate_index":None if conflicts else {"schema":1,"ports":merged},
            "new_reserved_ports":sorted(int(p) for p in set(merged)-set(orig)-set(src["rules"])) if not conflicts else [],
            "source_untouched":True,"production_ready":False,"applied":False,
            "warning":"完整來源編號索引包含已刪除／未選取端口；兩機有衝突即停止，不重編。只核對離線資料，實機監聽、DNS/IP 路由、自啟、防火牆需另外驗證。"}
def password(confirm=False):
    p=getpass.getpass("加密備份密碼（至少12字元）：")
    if confirm and p!=getpass.getpass("再次輸入："):raise ValueError("密碼不一致")
    return p
def ids_text(s):
    if not re.fullmatch(r"[0-9]+(?:,[0-9]+)*",s):raise ValueError("以逗號分隔固定編號")
    return [int(x) for x in s.split(",")]
def export(source,out,ids=None):
    b=encrypt(manifest(snapshot(source),ids),password(True));sha=write_new(out,b)
    print(json.dumps({"status":"BACKUP_CREATED_ONLY","encrypted_file":str(out),"sha256":sha,"source_untouched":True},ensure_ascii=False,indent=2))
def menu():
    print("BOOS | Socat SSH Manager v1.2.0-dev.4（離線預覽）")
    print("1–9. 原有功能保持 v1.1.16；本測試程式不執行")
    print("10. 備份全部中轉（加密）\n11. 還原備份（Dry Run）\n12. 複製全部中轉至另一部 VPS（加密匯出）\n13. 複製指定編號中轉（加密匯出）\n0. 退出")
    while True:
        c=input("請選擇：").strip()
        if c=="0":return
        try:
            if c in ("10","12","13"):
                source=input("來源離線副本目錄：").strip();selected=None
                if c=="13":
                    s=snapshot(source)
                    for p,r in sorted(s["rules"].items(),key=lambda x:x[1]["id"]):print(f'{r["id"]}. {p}')
                    selected=ids_text(input("固定編號（逗號分隔）：").strip())
                export(source,input("新 .boos 檔案路徑：").strip(),selected)
                if c in ("12","13"):print("用已核實 SSH host key 的 SCP 搬移加密檔，於目標執行選項11 Dry Run；不會自動登入或傳輸。")
            elif c=="11":
                b=read(input("加密備份路徑：").strip());sha=input("從來源獨立核對的 SHA256：").strip();s=snapshot(input("目標離線副本目錄：").strip())
                print(json.dumps(plan(decrypt(b,password(),sha),s),ensure_ascii=False,indent=2))
            else:print("預覽模式只接受 10–13 或 0")
        except (ValueError,OSError,KeyError,TypeError) as e:print("REFUSED:",e)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--version",action="version",version=VERSION);s=p.add_subparsers(dest="command")
    e=s.add_parser("backup");e.add_argument("--source",required=True);e.add_argument("--out",required=True);e.add_argument("--ids")
    r=s.add_parser("restore-preview");r.add_argument("--backup",required=True);r.add_argument("--sha256",required=True);r.add_argument("--target",required=True)
    s.add_parser("menu"); a=p.parse_args()
    if a.command=="backup":export(a.source,a.out,ids_text(a.ids) if a.ids else None)
    elif a.command=="restore-preview":
        result=plan(decrypt(read(a.backup),password(),a.sha256),snapshot(a.target));print(json.dumps(result,ensure_ascii=False,indent=2));return 2 if result["conflicts"] else 0
    else:menu()
    return 0
if __name__=="__main__":
    try:sys.exit(main())
    except (ValueError,OSError,KeyError,TypeError,EOFError,KeyboardInterrupt) as e:print("REFUSED:",e,file=sys.stderr);sys.exit(2)
