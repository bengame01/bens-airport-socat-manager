#!/usr/bin/env python3
"""BOOS Direct Transfer: one-time pinned TLS 1.3 pair, dry-run only."""
import argparse, base64, binascii, datetime, getpass, hashlib, hmac, ipaddress, json, os, pathlib, secrets, socket, ssl, struct, sys, tempfile, time
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import migration as m
import capture_readonly as capture
import ip_discovery
import restore_lab

VERSION="1.2.0-dev.18"
PREFIX="BOOS5."
PROTOCOL=b"BOOSDT5\x00"
PORT=38443
MAX_RECEIPT=16384
TTL=300
ATTEMPTS=5

def ip(s,bind=False):
    if not isinstance(s,str) or "%" in s:raise ValueError("請輸入 IPv4／IPv6 literal")
    a=ipaddress.ip_address(s)
    if a.is_multicast or a.is_link_local or (a.is_unspecified and not bind) or (isinstance(a,ipaddress.IPv6Address) and a.ipv4_mapped):
        raise ValueError("不支援此 IP")
    return str(a)
def port(p):
    if type(p) is not int or not 1024<=p<=65535:raise ValueError("配對端口必須 1024–65535")
    return p
def pair_code(advertise,p,pin,token):
    a={"ip":ip(advertise),"port":port(p),"pin":pin.hex(),"token":token.hex()}
    return PREFIX+base64.urlsafe_b64encode(m.encode(a)).decode().rstrip("=")
def parse_pair(code):
    if not isinstance(code,str) or not code.startswith(PREFIX) or len(code)>512:raise ValueError("配對碼格式錯誤")
    x=code[len(PREFIX):]
    if not m.re.fullmatch(r"[A-Za-z0-9_-]+",x):raise ValueError("配對碼格式錯誤")
    try:a=m.decode(base64.b64decode(x+"="*((-len(x))%4),altchars=b"-_",validate=True))
    except (ValueError,UnicodeError,binascii.Error):raise ValueError("配對碼格式錯誤") from None
    if not isinstance(a,dict) or set(a)!={"ip","port","pin","token"}:raise ValueError("配對碼欄位錯誤")
    for k in ("pin","token"):
        if not isinstance(a[k],str) or not m.re.fullmatch(r"[0-9a-f]{64}",a[k]):raise ValueError("配對碼指紋或密鑰格式錯誤")
    return ip(a["ip"]),port(a["port"]),bytes.fromhex(a["pin"]),bytes.fromhex(a["token"])
def backup_password(token):
    return hashlib.sha256(b"BOOS5 temporary backup key\x00"+token).hexdigest()
def cert_context(root):
    key=ec.generate_private_key(ec.SECP256R1())
    now=datetime.datetime.now(datetime.timezone.utc)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"BOOS temporary pairing")])
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now-datetime.timedelta(minutes=1)).not_valid_after(now+datetime.timedelta(minutes=10))
          .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True).sign(key,hashes.SHA256()))
    def write(p,b):
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as f:f.write(b)
    cp=root/"cert.pem";kp=root/"key.pem"
    write(cp,cert.public_bytes(serialization.Encoding.PEM))
    write(kp,key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(cp,kp)
    return ctx,cert.fingerprint(hashes.SHA256())
def timeout(sock,deadline,cap=10.0):
    n=deadline-time.monotonic()
    if n<=0:raise TimeoutError("配對已逾時")
    sock.settimeout(min(n,cap))
def recv_exact(sock,n,deadline):
    data=bytearray()
    while len(data)<n:
        timeout(sock,deadline)
        b=sock.recv(min(n-len(data),65536))
        if not b:raise EOFError("傳送中斷")
        data.extend(b)
    return bytes(data)
def send(sock,b,deadline):
    timeout(sock,deadline)
    sock.sendall(b)
def summary(plan,sha):
    return {"status":plan["status"],"backup_sha256":sha,"selected_count":len(plan["selected_ids"]),
            "new_count":sum(x["action"]=="PREVIEW_NEW" for x in plan["actions"]),
            "identical_count":sum(x["action"]=="SKIP_IDENTICAL" for x in plan["actions"]),
            "conflict_count":len(plan["conflicts"]),"applied":False,"production_ready":False}

def receiver(bind,advertise,p,load_target,on_ready,on_plan=lambda p:None,ttl=TTL,allow_ephemeral=False,on_manifest=None,planner=m.plan):
    """One authorized transfer only. No persistence or application of received rules."""
    address=ip(bind,True); adv=ip(advertise)
    fam=socket.AF_INET6 if ":" in address else socket.AF_INET
    if (":" in adv)!=(fam==socket.AF_INET6):raise ValueError("bind 與公布 IP 版本必須一致")
    if ipaddress.ip_address(address).is_loopback and not ipaddress.ip_address(adv).is_loopback:raise ValueError("loopback 只可公布 loopback IP")
    if not allow_ephemeral or p!=0:port(p)
    target=load_target()
    token=secrets.token_bytes(32)
    with tempfile.TemporaryDirectory(prefix="boos-pair-") as tmp:
        ctx,pin=cert_context(pathlib.Path(tmp))
        with socket.socket(fam,socket.SOCK_STREAM) as listen:
            if fam==socket.AF_INET6:listen.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
            listen.bind((address,p));listen.listen(5)
            p=listen.getsockname()[1]
            deadline=time.monotonic()+ttl
            on_ready(pair_code(adv,p,pin,token))
            tries=0
            while tries<ATTEMPTS:
                timeout(listen,deadline,ttl)
                raw,_=listen.accept();tries+=1
                authenticated=False
                try:
                    with raw:
                        timeout(raw,deadline,5)
                        with ctx.wrap_socket(raw,server_side=True) as conn:
                            got=recv_exact(conn,len(PROTOCOL)+32,deadline)
                            if not hmac.compare_digest(got,PROTOCOL+token):
                                continue
                            authenticated=True
                            # Consume token and remove listening socket BEFORE accepting payload.
                            listen.close()
                            send(conn,b"Y",deadline)
                            n=struct.unpack("!I",recv_exact(conn,4,deadline))[0]
                            if not 0<n<=m.LIMIT:raise ValueError("備份大小錯誤")
                            sha=recv_exact(conn,32,deadline).hex()
                            body=recv_exact(conn,n,deadline)
                            obj=m.decrypt(body,backup_password(token),sha)
                            # Recheck target snapshot. No production mutation.
                            fresh=load_target()
                            if fresh!=target:raise ValueError("接收期間目標配置變更，拒絕預覽")
                            result=planner(obj,fresh)
                            receipt=summary(result,sha)
                            on_plan(result)
                            if on_manifest is not None:on_manifest(obj,fresh,result)
                            encoded=m.encode(receipt)
                            send(conn,struct.pack("!I",len(encoded))+encoded,deadline)
                            return receipt
                except (OSError,EOFError,ValueError,KeyError,TypeError):
                    if authenticated:raise
                    # Unauthenticated, malformed, slow or wrong-token clients cannot send payload.
                    continue
            raise ValueError("錯誤配對達上限，接收已關閉")

def sender(code,source,ids=None,confirmed=False,ttl=TTL):
    addr,p,pin,token=parse_pair(code)
    if not confirmed:raise ValueError("請先確認配對目標")
    obj=m.manifest(source,ids);body=m.encrypt(obj,backup_password(token));sha=m.digest(body)
    deadline=time.monotonic()+ttl
    # This deliberately uses certificate PIN authentication, not Web PKI. No
    # token or backup sent before constant-time match against out-of-band pin.
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_NONE
    with socket.create_connection((addr,p),timeout=min(ttl,10)) as raw:
        timeout(raw,deadline,5)
        with ctx.wrap_socket(raw,server_hostname=None) as conn:
            der=conn.getpeercert(binary_form=True)
            if not der or not hmac.compare_digest(hashlib.sha256(der).digest(),pin):
                raise ValueError("接收機 TLS 指紋不符，未傳送配對密鑰或備份")
            send(conn,PROTOCOL+token,deadline)
            if recv_exact(conn,1,deadline)!=b"Y":raise ValueError("配對拒絕")
            send(conn,struct.pack("!I",len(body))+bytes.fromhex(sha),deadline);send(conn,body,deadline)
            length=struct.unpack("!I",recv_exact(conn,4,deadline))[0]
            if not 0<length<=MAX_RECEIPT:raise ValueError("收據大小錯誤")
            rec=m.decode(recv_exact(conn,length,deadline))
            if not isinstance(rec,dict) or rec.get("backup_sha256")!=sha or rec.get("applied") is not False or rec.get("production_ready") is not False or rec.get("status") not in ("DRY_RUN_ONLY","BLOCKED"):
                raise ValueError("收據不符；不重試，需重新配對")
            return rec

def live_snapshot(label):
    # Existing capture only reads live services/ports. Temporary copy removed.
    with tempfile.TemporaryDirectory(prefix="boos-readonly-") as tmp:
        path=pathlib.Path(tmp)/"snapshot"
        capture.capture(label,path)
        return m.snapshot(path)

def load(path,label):return m.snapshot(path) if path else live_snapshot(label)
def show_receipt(r):
    print(json.dumps(r,ensure_ascii=False,indent=2))
    print("只完成 Dry Run；無服務啟動、無設定寫入。")
def ready(code):
    print(f"可接收（{TTL} 秒；成功一次即關閉）")
    print("配對碼（只複製畀你自己另一部 VPS；唔好貼上聊天或公開）：")
    print(code,flush=True)
def show_plan(p):
    # Redacted output; no destination domains/IPs or keys in terminal receipt.
    print("目標預覽：",p["status"])
    for a in p["actions"]:
        mapping=f' (來源 #{a["source_id"]} → 本機 #{a["id"]})' if "source_id" in a else ""
        print(f'{a["id"]}. TCP {a["port"]}: {a["action"]}'+mapping)
    for c in p["conflicts"]:print("BLOCKED:",c)
def lab_apply(lab,obj,expected,plan):
    if plan["status"]=="BLOCKED":return
    print("隔離 LAB：自動模擬還原，只會更改臨時測試目錄，唔會修改系統或啟動真實服務。")
    print(json.dumps(lab.apply(obj,expected,confirmed=True),ensure_ascii=False,indent=2))

def menu(source_path=None,target_path=None,allow_external=True,lab=None):
    lab_sha=None
    while True:
        print("\nBOOS | Socat Direct Transfer v1.2.0-dev.18（配對測試）")
        print("原有正式 boos socat 1–9 不受影響；RC 只開放唯讀／隔離功能")
        print("1. 新增中轉（正式版）\n2. 查看中轉列表（唯讀）\n3. 端口及服務狀態（唯讀）\n4. 啟動中轉（正式版）\n5. 停止中轉（正式版）\n6. 重啟中轉（正式版）\n7. 刪除中轉（先備份，正式版）\n8. 刪除中轉（正式版）\n9. 一鍵升級（正式版，RC 停用）")
        if lab:print("LAB 模式：虛構資料；只使用 loopback／模擬服務狀態。")
        print("10. 備份全部中轉（本機明文）")
        print("11. 自動模擬還原（LAB）" if lab else "11. 還原備份（Dry Run）")
        print("12. 配對傳送全部中轉\n13. 配對傳送指定編號")
        print("14. 接收並自動模擬還原（LAB）" if lab else "14. 接收中轉配置（Dry Run）")
        print("0. 退出")
        c=input("請選擇：").strip()
        if c=="0":return
        try:
            if c in ("1","4","5","6","7","8","9"):
                print("RC 禁止修改正式服務或更新；原功能仍可在獨立正式版使用。")
            elif c in ("2","3"):
                snap=lab.snapshot() if lab else load(target_path,"READONLY")
                for p,r in sorted(snap["rules"].items(),key=lambda x:x[1]["id"]):
                    print(f'{r["id"]}. TCP {p} | {r["state"]["active"]} | {r["state"]["enabled"]}')
                if not snap["rules"]:print("沒有已核實中轉。")
            elif c=="10":
                if lab:
                    src=m.snapshot(restore_lab.SOURCE)
                    out=lab.root/"lab-export.boos.json"
                else:
                    src=load(source_path,"SOURCE")
                    print("注意：本機備份唔加密，包含中轉目標。保持私人保存，唔好上傳 GitHub 或公開。")
                    out=pathlib.Path(input("新 .boos.json 備份檔案路徑：").strip())
                    if input("按 Enter 確認明文備份（其他取消）：")!="":continue
                sha=m.write_plain(out,m.manifest(src))
                if lab:lab_sha=sha
                print(json.dumps({"status":"BACKUP_CREATED_ONLY","file":str(out),"sha256":sha,"encrypted":False,"source_untouched":True},ensure_ascii=False,indent=2))
            elif c=="11":
                if lab:
                    if lab_sha is None:
                        print("未有 LAB 備份，請先選擇 10。");continue
                    b=m.read(lab.root/"lab-export.boos.json");sha=lab_sha
                    s=lab.snapshot()
                else:
                    b=m.read(input("備份檔案路徑（.boos.json 或舊 .boos）：").strip());sha=input("來源 SHA256：").strip()
                    s=load(target_path,"TARGET")
                obj=m.decrypt(b,m.password(),sha) if b.startswith(m.MAGIC) else m.read_plain(b,sha)
                result=m.plan(obj,s);show_plan(result)
                if lab:lab_apply(lab,obj,s,result)
            elif c in ("12","13"):
                src=m.snapshot(restore_lab.SOURCE) if lab else load(source_path,"SOURCE")
                ids=None
                if c=="13":
                    for p,r in sorted(src["rules"].items(),key=lambda x:x[1]["id"]):print(f'{r["id"]}. TCP {p}')
                    ids=m.ids_text(input("固定編號（逗號分隔）：").strip())
                    m.select_ids(src,ids)
                code=getpass.getpass("貼上接收機一次性配對碼（不回顯）：")
                addr,p,_,_=parse_pair(code)
                if lab and not ipaddress.ip_address(addr).is_loopback:raise ValueError("LAB 只允許 loopback 配對")
                print("配對目標：",addr,p)
                if input("確認由已核實接收機取得配對碼？直接按 Enter，其他取消：")!="":continue
                show_receipt(sender(code,src,ids,confirmed=True))
            elif c=="14":
                print("隔離 LAB：使用 127.0.0.1" if lab else "正在自動偵測本機公網 IP...",flush=True)
                adv,origin=("127.0.0.1","隔離 LAB") if lab else ip_discovery.discover(allow_external)
                if adv:
                    print(f"公網 IP：{adv}（{origin}）")
                else:
                    print(origin)
                    adv=ip(input("請輸入對方可到達的本機 IP（手動後備）：").strip())
                print("注意：公網／出口 IP 不代表 TCP 接收端口可達。")
                bind="127.0.0.1" if lab else ("::" if ":" in adv else "0.0.0.0")
                print(f"將臨時監聽 TCP {PORT}，最長 {TTL} 秒；不修改防火牆。")
                if input("按 Enter 確認臨時監聽及接收 Dry Run（輸入其他內容取消）：")!="":continue
                received=[]
                load_target=lab.snapshot if lab else lambda:load(target_path,"TARGET")
                if lab:
                    show_receipt(receiver(bind,adv,PORT,load_target,ready,show_plan,on_manifest=lambda *args:received.append(args)))
                    if received:lab_apply(lab,*received[0])
                else:show_receipt(receiver(bind,adv,PORT,load_target,ready,show_plan))
            else:print("預覽模式只接受 10–14 或 0")
        except (ValueError,OSError,EOFError,KeyError,TypeError,RuntimeError) as e:print("REFUSED:",e)
def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("--version",action="version",version=VERSION);a.add_argument("--source");a.add_argument("--target");a.add_argument("--no-external-ip-lookup",action="store_true");a.add_argument("--lab",action="store_true",help="isolated synthetic restore and simulated service states");args=a.parse_args()
    if args.lab:
        if args.source or args.target:raise ValueError("LAB 只允許內置虛構資料")
        with restore_lab.Lab() as lab:menu(allow_external=False,lab=lab)
    else:menu(args.source,args.target,not args.no_external_ip_lookup)
if __name__=="__main__":
    try: main()
    except (KeyboardInterrupt,EOFError): print("\n已退出，臨時接收已關閉")
