#!/usr/bin/env bash
# Ben's Airport universal IPv4/IPv6 TCP Socat installer v1.1.16
set -Eeuo pipefail
umask 077
INSTALLER_VERSION=1.1.16
BOOS=/usr/local/bin/boos
DEST=/usr/local/sbin/socat-manager-dual
CFG=/etc/bens-socat-dual
BACKUPS=/var/backups/bens-socat-dual
MODE="${1:---install}"
die(){ echo "ERROR: $*" >&2; exit 1; }
case "$MODE" in
 --version) echo "$INSTALLER_VERSION"; exit 0;;
 --help|-h) echo "Usage: bash install-dual.sh [--install|--dry-run|--version|--help]"; exit 0;;
 --install|--dry-run) ;;
 *) die 'Unknown argument';;
esac
[[ $# -le 1 ]] || die 'Unexpected arguments'
render(){
cat <<'DUAL_SOURCE'
#!/usr/bin/env python3
"""Ben's Airport Socat Dual Stack Manager v1.1.16 (TCP only)."""
import argparse, datetime, fcntl, hashlib, ipaddress, json, os, pathlib, re, socket, subprocess, sys, tempfile, time

import urllib.request, urllib.parse, signal

VERSION = "1.1.16"
UPDATE_REPO = "bengame01/bens-airport-socat-manager"
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/branches/main"
UPDATE_RAW = f"https://raw.githubusercontent.com/{UPDATE_REPO}"
UPDATE_LIMIT = 1024 * 1024
CFG = pathlib.Path("/etc/bens-socat-dual")
BACKUP = pathlib.Path("/var/backups/bens-socat-dual")
UNITS = pathlib.Path("/etc/systemd/system")
PREFIX = "bens-socat-dual-"

def run(*args, check=True):
    return subprocess.run(args, check=check, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def port(value, low=1):
    if not re.fullmatch(r"[0-9]{1,5}", str(value)) or not low <= int(value) <= 65535:
        raise ValueError(f"端口範圍：{low}–65535")
    return int(value)

def rule(p, ingress, host, dest, egress):
    p, dest = port(p, 1024), port(dest)
    if ingress not in ("4", "6", "dual") or egress not in ("4", "6", "auto"):
        raise ValueError("IP 模式錯誤")
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        if "%" in host:
            raise ValueError("scoped address unsupported")
        addr = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.?", host) or len(host) > 253:
            raise ValueError("請輸入合法 IP 或 ASCII 域名")
        addr = None
    if addr is not None:
        if egress != "auto" and addr.version != int(egress):
            raise ValueError("目標 IP 與出口模式不符")
        host = str(addr)
    return dict(port=p, ingress=ingress, host=host, dest=dest, egress=egress)

def unit_name(p): return f"{PREFIX}{p}.service"
def config(p): return CFG / f"{p}.json"
def unit_path(p): return UNITS / unit_name(p)

def render(r):
    p, mode, host, dest, out = (r[k] for k in ("port", "ingress", "host", "dest", "egress"))
    listener = {"4": f"TCP4-LISTEN:{p}", "6": f"TCP6-LISTEN:{p},ipv6only=1",
                "dual": f"TCP6-LISTEN:{p},ipv6only=0"}[mode]
    proto = {"4": "TCP4", "6": "TCP6", "auto": "TCP"}[out]
    if ":" in host: host = f"[{host}]"
    return f"""[Unit]
Description=Ben's Airport TCP relay {p} ({mode} to {out})
Wants=network-online.target
After=network-online.target
[Service]
Type=simple
ExecStart=/usr/bin/socat {listener},reuseaddr,fork,keepalive {proto}:{host}:{dest},connect-timeout=10,keepalive
DynamicUser=yes
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
Restart=on-failure
RestartSec=3
[Install]
WantedBy=multi-user.target
"""

def read_rule(p):
    p = port(p, 1024)
    c, u = config(p), unit_path(p)
    if c.is_symlink() or u.is_symlink() or not c.is_file() or not u.is_file():
        raise ValueError("未找到可核實的雙棧中轉；不操作其他服務")
    r = json.loads(c.read_text())
    r = rule(r["port"], r["ingress"], r["host"], r["dest"], r["egress"])
    if r["port"] != p or u.read_text() != render(r):
        raise ValueError("設定與 systemd unit 不一致，拒絕修改")
    return r

def occupied(p):
    return bool(run("ss", "-H", "-ltn", "sport", "=", f":{p}").stdout.strip())

class DNSResolutionError(ValueError):
    pass

def check_route(r):
    if r["ingress"] != "4":
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, int(r["ingress"] == "6"))
            sock.bind(("::", 0))
    fam = {"4": socket.AF_INET, "6": socket.AF_INET6, "auto": socket.AF_UNSPEC}[r["egress"]]
    try:
        addrs = socket.getaddrinfo(r["host"], r["dest"], fam, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise DNSResolutionError(f'無法解析目標 {r["host"]}（出口 {r["egress"]}）：{exc}') from exc
    if not addrs: raise DNSResolutionError("DNS 未找到符合出口版本的位址")
    # DNS only: do not contact upstream without the operator's confirmed add action.
    return addrs

def upstream(r):
    errors = []
    for fam, kind, proto, _, addr in check_route(r):
        try:
            with socket.socket(fam, kind, proto) as sock:
                sock.settimeout(3)
                sock.connect(addr)
                return
        except OSError as exc: errors.append(str(exc))
    raise ValueError("上游 TCP 未連通；不建立中轉")

def check_local_port(p):
    if os.path.lexists(config(p)) or os.path.lexists(unit_path(p)):
        raise ValueError("已有設定，不覆寫")
    state = run("systemctl", "show", "-p", "LoadState", "--value", unit_name(p), check=False).stdout.strip()
    if state != "not-found": raise ValueError("服務已存在或無法驗證")
    if occupied(p): raise ValueError("TCP 端口已被使用，不覆寫")
    return p

def pre_add(r):
    check_local_port(r["port"])
    check_route(r)

def backup(p, files, note):
    snap = pathlib.Path(tempfile.mkdtemp(prefix=f"{p}-", dir=BACKUP))
    (snap / "note.txt").write_text(note + "\n")
    for name, content in files.items(): (snap / name).write_text(content)
    manifest = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(snap.iterdir()))
    (snap / "SHA256SUMS").write_text(manifest)
    print(f"備份：{snap}")

def exclusive(path, content, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "w") as f: f.write(content)
    except BaseException:
        path.unlink(missing_ok=True); raise

def probe_listener(r):
    modes = (socket.AF_INET, socket.AF_INET6) if r["ingress"] == "dual" else (socket.AF_INET if r["ingress"] == "4" else socket.AF_INET6,)
    for fam in modes:
        with socket.socket(fam, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect(("127.0.0.1" if fam == socket.AF_INET else "::1", r["port"]))

def add(r, yes=False):
    pre_add(r)
    print("[Dry Run]", r)
    print(render(r))
    if not yes and input("直接按 Enter 建立並開機自啟（輸入其他內容取消）：") != "":
        print("已取消，未修改中轉設定"); return
    pre_add(r); upstream(r)
    p = r["port"]; data = json.dumps(r, indent=2) + "\n"; u = render(r)
    # Reserve ID before writing a service: a failed addition may leave a reserved ID.
    ids = sync_ids([p] + [row["port"] for row in verified_rules()], persist=True)
    print(f"固定中轉編號：{ids[p]}")
    backup(p, {"planned.json":data, "planned.service":u}, "Fresh install, no prior dual-stack rule")
    made_c = made_u = attempted = False
    try:
        exclusive(config(p), data); made_c = True
        exclusive(unit_path(p), u, 0o644); made_u = True
        run("systemctl", "daemon-reload")
        attempted = True
        run("systemctl", "enable", "--now", unit_name(p))
        for _ in range(8):
            try:
                run("systemctl", "is-active", "--quiet", unit_name(p))
                probe_listener(r); break
            except (OSError, subprocess.CalledProcessError): time.sleep(1)
        else: raise ValueError("本地監聽連線驗證失敗")
        print("PASS：本地監聽 TCP 測試及獨立上游 TCP 檢查成功；外部端到端仍須驗收")
    except BaseException:
        if attempted:
            stop = run("systemctl", "disable", "--now", unit_name(p), check=False)
            if stop.returncode:
                print("回滾未完成：停用失敗，保留檔案供人工處理", file=sys.stderr)
                raise
        if made_u: unit_path(p).unlink()
        if made_c: config(p).unlink()
        if made_u: run("systemctl", "daemon-reload", check=False)
        print("已嘗試回滾本次新增；備份保留", file=sys.stderr); raise

def display_rule(r):
    modes = {"4": "IPv4", "6": "IPv6", "dual": "IPv4+IPv6", "auto": "自動"}
    host = f'[{r["host"]}]' if ":" in r["host"] else r["host"]
    return f'{r["port"]} | {modes[r["ingress"]]} | {host}:{r["dest"]} | {modes[r["egress"]]}'

def verified_rules(report=False):
    rows = []
    for c in sorted(CFG.glob("*.json"), key=lambda f: (not f.stem.isdigit(), int(f.stem) if f.stem.isdigit() else f.stem)):
        try:
            rows.append(read_rule(c.stem))
        except (ValueError, KeyError, OSError, TypeError, AttributeError) as exc:
            if report: print(c.name, "需人工核查，無法選擇", exc)
    return rows

def id_path():
    return CFG / "relay-ids.v1"

def unique_json_pairs(pairs):
    result = {}
    for key, val in pairs:
        if key in result: raise ValueError("固定編號資料有重複鍵")
        result[key] = val
    return result

def load_ids():
    path = id_path()
    if not os.path.lexists(path):
        # Never silently renumber if there is evidence of a previously written index.
        if any(BACKUP.glob("relay-ids-*")):
            raise ValueError("固定編號索引遺失；請人工核對備份，拒絕重新編號")
        return {}
    if path.is_symlink() or not path.is_file():
        raise ValueError("固定編號索引不安全")
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("固定編號索引過大")
    data = json.loads(path.read_text(), object_pairs_hook=unique_json_pairs)
    if not isinstance(data, dict) or set(data) != {"schema", "ports"} or type(data["schema"]) is not int or data["schema"] != 1 or not isinstance(data["ports"], dict):
        raise ValueError("固定編號索引格式錯誤")
    ids = {}
    for key, val in data["ports"].items():
        if str(port(key, 1024)) != key or type(val) is not int or not 1 <= val <= 64512:
            raise ValueError("固定編號索引資料錯誤")
        ids[int(key)] = val
    if len(set(ids.values())) != len(ids) or set(ids.values()) != set(range(1, len(ids)+1)):
        raise ValueError("固定編號索引重複或不連續")
    return ids

def sync_ids(ports, persist=False):
    ids = load_ids()
    original = dict(ids)
    for p in sorted(set(ports)):
        p = port(p, 1024)
        if p not in ids: ids[p] = len(ids) + 1
    if persist and (ids != original or not id_path().exists()):
        data = json.dumps({"schema": 1, "ports": {str(k): v for k,v in ids.items()}}, indent=2, sort_keys=True) + "\n"
        # Preserve the candidate index in a private, checksummed snapshot. If a write
        # fails, stop rather than recreate IDs on the next launch.
        backup("relay-ids", {"relay-ids.v1": data}, "Fixed relay ID index; retains reserved ports")
        fd, name = tempfile.mkstemp(prefix=".relay-ids-", dir=CFG)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
            os.replace(name, id_path())
            dirfd = os.open(CFG, os.O_RDONLY | os.O_DIRECTORY)
            try: os.fsync(dirfd)
            finally: os.close(dirfd)
        finally:
            pathlib.Path(name).unlink(missing_ok=True)
    return ids

def list_rules(persist=False):
    print()
    print("=" * 64)
    print("現有雙棧管理器中轉列表")
    print("固定編號 | 本地端口 | 入口 | 目標地址及端口 | 出口 | 狀態 | 開機自啟")
    print("-" * 64)
    verified = verified_rules(report=True)
    ids = sync_ids([r["port"] for r in verified], persist=persist)
    known = ids if persist else load_ids()
    rows = {}
    for r in sorted(verified, key=lambda r: ids[r["port"]]):
        p = r["port"]
        name = unit_name(p)
        state = run("systemctl", "is-active", name, check=False).stdout.strip() or "unknown"
        enabled = run("systemctl", "is-enabled", name, check=False).stdout.strip() or "unknown"
        if p in known:
            rows[ids[p]] = r
            label = str(ids[p])
        else:
            label = f"{ids[p]}（預覽，未固定）"
        print(f"{label}. {display_rule(r)} | {state} | {enabled}")
    if not verified: print("沒有可操作的雙棧管理器中轉。")
    print("=" * 64)
    return rows

def act(p, action, expected=None):
    r = read_rule(p); p = r["port"]
    if expected is not None and r != expected:
        raise ValueError("選定規則已改變，請重新選擇")
    print("已選擇中轉：", display_rule(r))
    if action == "status":
        print(run("systemctl","status","--no-pager",unit_name(p),check=False).stdout); return
    label = {"start":"啟動","stop":"停止","restart":"重新啟動","delete":"刪除（先備份）","delete_nobackup":"刪除（唔要備份）"}[action]
    if action == "delete":
        print("注意：刪除會停止此中轉及現有連線，操作前會保留備份。")
    elif action == "delete_nobackup":
        print("警告：刪除會停止此中轉及現有連線，本次不建立備份。舊有備份不受影響。")
    if input(f"直接按 Enter 確認{label}端口 {p}（輸入其他內容取消）：") != "":
        print("已取消"); return
    if read_rule(p) != r:
        raise ValueError("選定規則已改變，請重新選擇")
    if action in ("delete", "delete_nobackup"):
        if action == "delete":
            backup(p, {"rule.json":config(p).read_text(), "rule.service":unit_path(p).read_text()}, "Before removing managed rule")
        run("systemctl","disable","--now",unit_name(p))
        unit_path(p).unlink(); config(p).unlink()
        run("systemctl","daemon-reload")
    else: run("systemctl",action,unit_name(p))
    print("完成")


def version_tuple(text):
    if not isinstance(text, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})", text):
        raise ValueError("版本格式錯誤")
    return tuple(int(x) for x in text.split("."))

def fetch_update_url(url, hostname, limit):
    req = urllib.request.Request(f"{url}?nocache={time.time_ns()}", headers={
        "Cache-Control":"no-cache, no-store, max-age=0", "Pragma":"no-cache",
        "User-Agent":"Bens-Airport-Socat-Updater/1.1", "Accept":"application/vnd.github+json" if hostname == "api.github.com" else "*/*"})
    with urllib.request.urlopen(req, timeout=5) as res:
        endpoint = urllib.parse.urlparse(res.geturl())
        if endpoint.scheme != "https" or endpoint.hostname != hostname:
            raise ValueError("更新來源不符")
        data = res.read(limit + 1)
    if len(data) > limit: raise ValueError("更新檔案超過大小限制")
    return data

def latest_head():
    branch = json.loads(fetch_update_url(UPDATE_API, "api.github.com", 262144).decode("utf-8"))
    head = branch["commit"]["sha"]
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}", head):
        raise ValueError("GitHub 最新提交格式錯誤")
    return head

def download_update(head, path, limit):
    if not re.fullmatch(r"[0-9a-f]{40}", head): raise ValueError("提交格式錯誤")
    return fetch_update_url(f"{UPDATE_RAW}/{head}/{path}", "raw.githubusercontent.com", limit)

def check_update():
    try:
        head = latest_head()
        manifest = json.loads(download_update(head, "updates/dual.json", 4096).decode("utf-8"))
        version = manifest["version"]; checksum = manifest["sha256"]
        latest = version_tuple(version)
        if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise ValueError("更新校驗碼格式錯誤")
        if latest < version_tuple(VERSION): return None, f"GitHub 版本資訊較舊（{version}），拒絕降級"
        if latest == version_tuple(VERSION): return None, f"已是最新版本（GitHub {version}）"
        return (version, checksum, head), f"有新版本 {version}，請選 9 一鍵升級"
    except (OSError, ValueError, KeyError, TypeError):
        return None, "未能確認 GitHub 最新版本（可選 9 重試）"

def upgrade(candidate=None, message=None):
    if candidate is None: candidate, message = check_update()
    print(message)
    if not candidate: return False
    version, checksum, head = candidate
    print(f"正在升級 {VERSION} → {version}；現有中轉服務不重啟……", flush=True)
    try:
        data = download_update(head, f"releases/v{version}/install-dual.sh", UPDATE_LIMIT)
        if hashlib.sha256(data).hexdigest() != checksum:
            raise ValueError("SHA256 不符；已停止，未執行安裝")
        with tempfile.TemporaryDirectory(prefix="bens-socat-update-") as directory:
            path = pathlib.Path(directory) / "install-dual.sh"
            path.write_bytes(data); path.chmod(0o600)
            run("bash", "-n", str(path))
            actual = run("bash", str(path), "--version").stdout.strip()
            if actual != version: raise ValueError("安裝器版本與更新資訊不符")
            result = subprocess.run(["bash", str(path), "--install"])
            if result.returncode: raise ValueError("升級器未成功完成；請核查輸出")
            actual = run(sys.executable, str(pathlib.Path(__file__).resolve()), "--version").stdout.strip()
            if actual != version: raise ValueError("新版管理器版本驗證失敗")
        print(f"升級完成：{version}；將重新開啟管理選單")
        return True
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"升級未完成：{exc}", file=sys.stderr)
        return False

def prompt_field(label, validator, default=None):
    while True:
        value = input(label).strip()
        if not value and default is not None: value = default
        try:
            return validator(value)
        except ValueError as exc:
            print(f"輸入錯誤：{exc}，請重新輸入。")

def input_choice(value, choices):
    value = value.lower()
    if value not in choices: raise ValueError("請選擇 " + " / ".join(choices))
    return value

def prompt_host(value):
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", value):
        try: ipaddress.IPv4Address(value)
        except ValueError: raise ValueError("IPv4 地址格式錯誤") from None
    return rule(1024, "dual", value, 1, "auto")["host"]

def new_relay_wizard():
    p = prompt_field("本地端口 (1024-65535)：", lambda v: check_local_port(port(v, 1024)))
    mode = prompt_field("入口 4 / 6 / dual [dual]：", lambda v: input_choice(v, ("4","6","dual")), "dual")
    host = prompt_field("目標 IPv4 / IPv6 / 域名：", prompt_host)
    dp = prompt_field("目標端口 (1-65535)：", port)
    def validate_egress(value):
        value = input_choice(value, ("4","6","auto"))
        rule(p, mode, host, dp, value)
        return value
    out = prompt_field("出口 4 / 6 / auto [auto]：", validate_egress, "auto")
    return rule(p, mode, host, dp, out)

def create_relay_interactive():
    r = new_relay_wizard()
    while True:
        try:
            add(r)
            return
        except DNSResolutionError as exc:
            print(f"DNS 解析失敗：{exc}")
            print("未建立中轉；已保留本地端口及其他設定。")
            print("1. 重試 DNS 解析")
            print("2. 重新輸入目標地址")
            print("3. 修改出口 IP 模式")
            print("0. 取消，返回主選單")
            selected = prompt_field("請選擇 [1]：", lambda v: input_choice(v, ("1","2","3","0")), "1")
            if selected == "0": return
            if selected == "1": continue
            host, out = r["host"], r["egress"]
            if selected == "2":
                host = prompt_field("目標 IPv4 / IPv6 / 域名：", prompt_host)
                try:
                    r = rule(r["port"], r["ingress"], host, r["dest"], out)
                    continue
                except ValueError:
                    print("新目標與原出口 IP 模式不符，請重新選擇出口。")
            def valid_out(value):
                value = input_choice(value, ("4","6","auto"))
                rule(r["port"], r["ingress"], host, r["dest"], value)
                return value
            out = prompt_field("出口 4 / 6 / auto [auto]：", valid_out, "auto")
            r = rule(r["port"], r["ingress"], host, r["dest"], out)

def interactive(auto_update=True):
    print("正在檢查版本更新……", flush=True)
    candidate, update_message = check_update()
    if auto_update and candidate:
        print("發現新版本，正在自動升級……", flush=True)
        if upgrade(candidate, update_message):
            return True
        update_message = "自動升級未完成；保留現有選單，可選 9 重試"
    sync_ids([r["port"] for r in verified_rules()], persist=True)
    while True:
        print()
        print("=" * 48)
        print("BOOS | Socat SSH Manager")
        print(f"IPv4 + IPv6 雙棧版  |  v{VERSION}")
        print("版本更新：" + update_message)
        print("=" * 48)
        print("1. 新增中轉（Dry Run 確認）")
        print("2. 查看中轉列表")
        print("3. 端口、服務狀態檢查")
        print("4. 啟動中轉")
        print("5. 停止中轉")
        print("6. 重新啟動中轉")
        print("7. 刪除中轉（先備份）")
        print("8. 刪除中轉（唔要備份）")
        print("9. 一鍵升級")
        print("-" * 48)
        print("0. 退出（或 Ctrl+C）")
        print("=" * 48)
        try:
            choice = input("請選擇：")
            if choice == "0": return
            if choice == "1":
                create_relay_interactive()
            elif choice == "2": list_rules(persist=True)
            elif choice == "9":
                if upgrade(): return True
                _, update_message = check_update()
            elif choice in ("3","4","5","6","7","8"):
                if choice == "8": print("刪除中轉（唔要備份）；如要升級請取消後選 9。")
                rows = list_rules(persist=True)
                if not rows: continue
                selected = input("請輸入列表上嘅固定編號（0 或 Enter 取消）：").strip()
                if selected in ("", "0"): continue
                if not re.fullmatch(r"[0-9]{1,9}", selected) or int(selected) not in rows:
                    print("無效編號，未操作任何中轉"); continue
                target = rows[int(selected)]
                act(target["port"], {"3":"status","4":"start","5":"stop","6":"restart","7":"delete","8":"delete_nobackup"}[choice], expected=target)
        except (EOFError, KeyboardInterrupt): return
        except (ValueError, OSError, subprocess.CalledProcessError, KeyError) as exc: print(f"ERROR: {exc}", file=sys.stderr)

def acquire_manager_lock(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError("另一個管理選單仍在運行或已暫停。請在原終端輸入 jobs -l；若顯示 Stopped，使用 fg %編號 後按 Ctrl+C，再執行 boos socat。請勿刪除鎖檔。") from None

def configure_interactive_signals():
    # A suspended manager keeps its flock; ignore terminal suspend instead.
    # Explicit exit / Ctrl+C release the lock normally.
    signal.signal(signal.SIGTSTP, signal.SIG_IGN)

def main():
    parser = argparse.ArgumentParser(description="Ben's Airport IPv4/IPv6 TCP relay manager")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--no-auto-update", action="store_true", help="Skip automatic installation at startup; option 9 still works")
    parser.add_argument("--dry-run", nargs=5, metavar=("PORT","INGRESS","HOST","DEST","EGRESS"))
    args = parser.parse_args()
    if args.dry_run:
        print(render(rule(*args.dry_run))); return
    if os.geteuid() != 0: raise ValueError("請用 root 執行")
    if not CFG.is_dir() or not BACKUP.is_dir(): raise ValueError("請先執行雙棧安裝器")
    if not args.list: configure_interactive_signals()
    reload_menu = False
    with open("/run/lock/bens-socat-dual.lock","a") as lock:
        acquire_manager_lock(lock)
        if args.list: list_rules()
        else: reload_menu = bool(interactive(auto_update=not args.no_auto_update))
    if reload_menu:
        os.execv(sys.executable, [sys.executable, str(pathlib.Path(__file__).resolve()), "--no-auto-update"])

if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt:
        print("\n已退出管理選單")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr); sys.exit(1)
DUAL_SOURCE
}
render_launcher(){
cat <<'BOOS_LAUNCHER'
#!/usr/bin/env bash
# Ben's Airport command launcher
set -euo pipefail
case "${1:-}" in
 socat)
  shift
  exec /usr/local/sbin/socat-manager-dual "$@"
  ;;
 --help|-h|'')
  printf '%s\n' 'Ben’s Airport | boos' 'Usage: boos socat [--list|--version|--help]'
  ;;
 *)
  echo 'Unknown command. Use: boos socat' >&2
  exit 2
  ;;
esac
BOOS_LAUNCHER
}
check_launcher(){
 local existing
 [[ ! -L "$BOOS" ]] || die 'Existing boos symlink; refusing to overwrite'
 existing="$(type -P boos || true)"
 if [[ -n "$existing" && "$existing" != "$BOOS" ]]; then
  die "Existing boos command at $existing; refusing to shadow"
 fi
 if [[ -e "$BOOS" ]]; then
  [[ -f "$BOOS" && -x "$BOOS" ]] && cmp -s "$BOOS" <(render_launcher) || die 'Unknown existing boos command; refusing to overwrite'
 fi
}
known_manager(){
 case "$(sha256sum "$DEST" | cut -d' ' -f1)" in
  a82579c6ff60554c9e180b5ba15f4b13057382d2c8f944ee2738db01b9b0b97f|2945ecc7e2621e90ff42d9602d96f54215ead40aefb61bcefb8d25a8ae2dce0d|d930c3bfd143854c96af744210ba683c21ba04a3847162f65e428c8353adc28d|1788fe2570d6f3db571133460c7ceb7511ebb9f4f87a60fce6b4744a1e4c3124|3717ce22df8cf8f6a73f44675cbe95cd4f7587b13f810828f45defe52ae2b07f|daa7c00dca89d5083bd834614caa0c1e5e5fc904064b78d4f96e3d53292eb334|1d0c858d55f6788ec6729f52bcaed0540a0e65905da2f000f7e8ac9ee6847c95|5b4462406641be9ea84854514f4d5ec346e0534785265595c57f104768310415|4f9ce9c0441c9462d4160415702f8a69cae86f8b2e5c33d0418343767389cac4|3367cb5fd6f5d01a0113ce85aa23dfb8b4b24e9ea2e4d6a3cb5ffc5b40f00a58|29b0e8ccd2bf6623f8a04040222e700aa2c28f721bda32d633eb34f091c297bb|3343519d961eb4e4ca7243970f654e66a69e90d3b88fd695413ec0c575a49275|286ca19fecf0d1da6ea09f0422d4a1f449544ed265d6ecdf2bb8e2bcb9fca6d2|51d2bd3769382cf27f376017102eb8735d631ba400e2069ae5f5c171293c85a2|4ccd4cbddcff00a0bf56e09ccc7122d06c1acd1a2ce1799b1b13544a0e16c56e) return 0;;
  *) return 1;;
 esac
}
preflight(){
 check_launcher
 [[ $EUID -eq 0 ]] || die 'Run in a root SSH session or use sudo'
 [[ -r /etc/os-release ]] || die 'Unknown OS'
 . /etc/os-release
 case "${ID:-}" in
 debian) [[ "${VERSION_ID:-}" =~ ^([0-9]+)(\.[0-9]+)?$ ]] && (( 10#${BASH_REMATCH[1]} >= 12 )) || die 'Debian 12+ required';;
 ubuntu) [[ "${VERSION_ID:-}" =~ ^([0-9]+)\.([0-9]+)$ ]] && (( 10#${BASH_REMATCH[1]} > 22 || (10#${BASH_REMATCH[1]} == 22 && 10#${BASH_REMATCH[2]} >= 4) )) || die 'Ubuntu 22.04+ required';;
 *) die 'Only Debian 12+ and Ubuntu 22.04+ supported';;
 esac
 [[ -d /run/systemd/system ]] && command -v systemctl >/dev/null || die 'Running systemd required'
 command -v apt-get >/dev/null || die 'APT required'
 for path in "$DEST" "$CFG" "$BACKUPS"; do [[ ! -L "$path" ]] || die "Unexpected symlink: $path"; done
 for path in "$CFG" "$BACKUPS"; do [[ ! -e "$path" || -d "$path" ]] || die "Not a directory: $path"; done
 if [[ -e "$DEST" ]]; then
  [[ -f "$DEST" && -x "$DEST" ]] || die 'Invalid existing dual manager'
  if ! cmp -s "$DEST" <(render); then
   known_manager || die 'Unknown existing dual manager; refusing to overwrite'
   echo 'Recognized previous dual manager; will back up and update manager only.'
  fi
 fi
 echo "Preflight PASS: ${PRETTY_NAME}. No existing services will change."
}
preflight
if [[ "$MODE" == --dry-run ]]; then
 echo '[DRY RUN] Would install missing socat, iproute2 and python3, install or upgrade the dual-stack manager, and add the boos socat launcher.'
 exit 0
fi
command -v flock >/dev/null || die 'flock required'
exec 9>/run/lock/bens-socat-dual-install.lock
flock -n 9 || die 'Installer is already running'
preflight
pkgs=()
[[ -x /usr/bin/socat ]] || pkgs+=(socat)
command -v ss >/dev/null || pkgs+=(iproute2)
command -v python3 >/dev/null || pkgs+=(python3)
if (( ${#pkgs[@]} )); then
 export DEBIAN_FRONTEND=noninteractive
 apt-get update
 apt-get install -y --no-install-recommends "${pkgs[@]}"
fi
[[ -x /usr/bin/socat ]] && command -v ss >/dev/null && command -v python3 >/dev/null || die 'Dependency missing'
preflight
render | python3 -c 'import sys; compile(sys.stdin.read(), "socat-manager-dual", "exec")'
[[ -d "$CFG" ]] || install -d -m 0700 "$CFG"
[[ -d "$BACKUPS" ]] || install -d -m 0700 "$BACKUPS"
# Stage and verify both programs before touching either destination.
# The EXIT trap rolls back only files owned by this transaction.
manager_tmp= launcher_tmp= manager_snap= launcher_snap=
manager_inode= launcher_inode= old_hash= old_inode=
committed=0
file_inode(){ stat -c '%d:%i' -- "$1"; }
same_inode(){ [[ -n "$2" && ! -L "$1" && -f "$1" && "$(file_inode "$1")" == "$2" ]]; }
cleanup_transaction(){
 local rc=$? rollback_failed=0 restore_tmp=
 trap - EXIT INT TERM
 set +e
 if (( ! committed )); then
  if same_inode "$BOOS" "$launcher_inode"; then
   rm -- "$BOOS" || rollback_failed=1
  elif [[ -n "$launcher_inode" && ( -e "$BOOS" || -L "$BOOS" ) ]]; then
   echo 'Rollback: launcher was replaced externally; refusing to overwrite' >&2
   rollback_failed=1
  fi
  if same_inode "$DEST" "$manager_inode"; then
   if [[ -n "$old_hash" ]]; then
    if [[ "$(sha256sum "$manager_snap/socat-manager-dual.previous" | cut -d' ' -f1)" == "$old_hash" ]]; then
     restore_tmp=$(mktemp /usr/local/sbin/.socat-restore-XXXXXX)
     if [[ -n "$restore_tmp" ]] && cp -a -- "$manager_snap/socat-manager-dual.previous" "$restore_tmp" &&
        [[ "$(sha256sum "$restore_tmp" | cut -d' ' -f1)" == "$old_hash" ]] &&
        same_inode "$DEST" "$manager_inode" && mv -T -- "$restore_tmp" "$DEST" &&
        [[ "$(sha256sum "$DEST" | cut -d' ' -f1)" == "$old_hash" ]]; then
      echo 'Rollback: previous manager restored' >&2
     else
      rollback_failed=1
     fi
    else
     echo 'Rollback: previous manager backup checksum mismatch' >&2
     rollback_failed=1
    fi
   else
    rm -- "$DEST" || rollback_failed=1
   fi
  elif [[ -n "$manager_inode" ]]; then
   if [[ -n "$old_hash" ]]; then
    if ! same_inode "$DEST" "$old_inode" || [[ "$(sha256sum "$DEST" | cut -d' ' -f1)" != "$old_hash" ]]; then
     echo 'Rollback: manager changed externally; refusing to overwrite' >&2
     rollback_failed=1
    fi
   elif [[ -e "$DEST" || -L "$DEST" ]]; then
    echo 'Rollback: manager appeared externally; refusing to overwrite' >&2
    rollback_failed=1
   fi
  fi
 fi
 for tmp in "$manager_tmp" "$launcher_tmp" "$restore_tmp"; do
  [[ -z "$tmp" ]] || rm -f -- "$tmp"
 done
 if (( rollback_failed )); then
  echo 'ERROR: rollback incomplete; preserve backups and check manually' >&2
  exit 1
 fi
 exit "$rc"
}
trap cleanup_transaction EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if ! cmp -s "$DEST" <(render); then
 manager_snap=$(mktemp -d "$BACKUPS/installer-XXXXXX")
 render > "$manager_snap/socat-manager-dual"
 if [[ -e "$DEST" ]]; then
  [[ ! -L "$DEST" && -f "$DEST" ]] && known_manager || die 'Existing manager changed; refusing overwrite'
  old_inode=$(file_inode "$DEST")
  old_hash=$(sha256sum "$DEST" | cut -d' ' -f1)
  cp -a -- "$DEST" "$manager_snap/socat-manager-dual.previous"
  [[ "$(sha256sum "$manager_snap/socat-manager-dual.previous" | cut -d' ' -f1)" == "$old_hash" ]] || die 'Previous manager backup verification failed'
 fi
 (cd "$manager_snap" && sha256sum socat-manager-dual* > SHA256SUMS && sha256sum -c SHA256SUMS)
 manager_tmp=$(mktemp /usr/local/sbin/.socat-dual-XXXXXX)
 cp -- "$manager_snap/socat-manager-dual" "$manager_tmp"
 chmod 0755 "$manager_tmp"
 cmp -s "$manager_tmp" <(render) && [[ "$(python3 "$manager_tmp" --version)" == "$INSTALLER_VERSION" ]] || die 'Staged manager verification failed'
fi
check_launcher
if [[ ! -e "$BOOS" ]]; then
 launcher_snap=$(mktemp -d "$BACKUPS/launcher-XXXXXX")
 render_launcher > "$launcher_snap/boos"
 (cd "$launcher_snap" && sha256sum boos > SHA256SUMS && sha256sum -c SHA256SUMS)
 launcher_tmp=$(mktemp /usr/local/bin/.boos-XXXXXX)
 cp -- "$launcher_snap/boos" "$launcher_tmp"
 chmod 0755 "$launcher_tmp"
 bash -n "$launcher_tmp"
 cmp -s "$launcher_tmp" <(render_launcher) || die 'Staged launcher verification failed'
fi
# Recheck destinations immediately before publication.
check_launcher
if [[ -n "$manager_tmp" ]]; then
 manager_inode=$(file_inode "$manager_tmp")
 if [[ -n "$old_hash" ]]; then
  same_inode "$DEST" "$old_inode" && [[ "$(sha256sum "$DEST" | cut -d' ' -f1)" == "$old_hash" ]] || die 'Existing manager changed during upgrade'
  mv -T -- "$manager_tmp" "$DEST"
 else
  ln -- "$manager_tmp" "$DEST"
 fi
fi
cmp -s "$DEST" <(render) && [[ "$(python3 "$DEST" --version)" == "$INSTALLER_VERSION" ]] || die 'Installed manager verification failed'
if [[ -n "$launcher_tmp" ]]; then
 launcher_inode=$(file_inode "$launcher_tmp")
 ln -- "$launcher_tmp" "$BOOS" || die 'Cannot create launcher without overwriting'
fi
cmp -s "$BOOS" <(render_launcher) && [[ -x "$BOOS" && ! -L "$BOOS" ]] || die 'Launcher verification failed'
committed=1
if [[ -n "$old_hash" ]]; then echo "Updated known previous manager; backup: $manager_snap"; fi
echo 'No relay ports activated. Existing IPv4 manager and firewall unchanged.'
printf '\n安裝完成\nboos socat\n'
