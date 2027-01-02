# BOOS Socat 管理系統

Ben’s Airport · 純 SSH 終端 TCP 中轉管理工具

**IPv4 + IPv6 雙棧｜v1.2.3｜Debian 12+ / Ubuntu 22.04+**

無需網站、Docker、Nginx、資料庫或 XBoard。適用於符合系統要求的 VPS，不綁定地區、IP、域名或端口。

## 一鍵安裝

先確認 VPS 身份及備份現有設定。請使用 root SSH 終端，需要 systemd、APT 及 curl。

### 01 · 安裝

```bash
curl -fsSL https://raw.githubusercontent.com/bengame01/bens-airport-socat-manager/main/install-dual.sh | bash
```

> 簡短指令直接執行下載腳本，無獨立 SHA256 驗證。建議使用下方帶校驗嘅安裝方式，尤其係正式 VPS。

<details>
<summary>推薦：完整安裝指令（包含 SHA256 及 Bash 語法驗證）</summary>

```bash
(set -e; d=$(mktemp -d); trap 'rm -rf -- "$d"' EXIT; cd "$d"; base=https://raw.githubusercontent.com/bengame01/bens-airport-socat-manager/main; curl -fsSL "$base/install-dual.sh" -o install-dual.sh; curl -fsSL "$base/install-dual.sh.sha256" -o install-dual.sh.sha256; sha256sum -c install-dual.sh.sha256; bash -n install-dual.sh; bash install-dual.sh)
```

兩者均信任 GitHub 原始碼；同源 SHA256 並非獨立數碼簽章。

</details>

### 02 · 開啟管理系統

```bash
boos socat
```

唯讀查看列表（不建立固定編號索引）：

```bash
boos socat --list
```

暫停本次啟動的自動更新檢查及安裝（下次正常啟動可再更新）：

```bash
boos socat --no-auto-update
```

## 管理選單

| 編號 | 功能 |
| --- | --- |
| 1 | 新增中轉（Dry Run 確認） |
| 2 | 查看中轉列表 |
| 3 | 端口、服務狀態檢查 |
| 4 | 啟動中轉 |
| 5 | 停止中轉 |
| 6 | 重新啟動中轉 |
| 7 | 刪除中轉（先備份） |
| 8 | 刪除中轉（唔要備份） |
| 10 | 備份全部中轉（本機私人明文） |
| 11 | 還原備份 |
| 12 | 配對傳送全部中轉 |
| 13 | 配對傳送指定編號 |
| 14 | 接收中轉配置／還原 |
| 0 | 返回選單（獨立運行時退出） |
| 00 | 退出 |

新增時可設定入口 IPv4 / IPv6 / dual、目標 IP 或域名、目標端口及出口 IPv4 / IPv6 / auto。先閱讀預覽，再確認操作。現有中轉的固定編號不因新增或刪除其他中轉而改變。

## 版本及功能

v1.2.3：修正 v1.2.2 安裝器內嵌 SHA256 未同步問題；新增 `--verify-archive` 及安裝／Dry Run 前校驗，不變更轉發設定。

v1.2.2：第 14 項跨機配對保留接收機固定編號，相同設定及自啟狀態略過，新項目用本機編號；衝突整批拒絕。第 11 項本機還原維持嚴格索引。配合 Toolkit v1.0.6，0 返回主選單、00 完全退出。通過隔離測試，尚未實機驗收。

v1.2.1：取消 9 號手動升級，保留原本 1–8、10–14、0 編號；執行 `boos socat` 自動檢查及安裝更新。升級失敗可退出後重新開啟重試，亦可使用上方校驗安裝指令。

| 項目 | 雙棧版 v1.2.3 |
| --- | --- |
| TCP IPv4 / IPv6 | 支援 |
| UDP | 未支援 |
| 固定中轉編號 | 支援 |
| 每條中轉獨立 systemd 服務 | 支援 |
| 備份及安裝交易回滾 | 支援 |
| 跨 VPS 配對複製 | 支援（TCP 38443；TLS 1.3） |
| 啟動時自動檢查及升級 | 支援 |
| 自動選擇最低延遲路線 / 故障轉移 | 未支援 |

v1.2.0 在 Debian 13 目標機完成實際升級、7 條既有中轉列表、一鍵備份及相同配置還原驗收；前一 RC 曾完成跨 VPS 7 條實際複製及外網 TCP 驗收。並非所有 VPS 或新功能組合均已實測，端到端吞吐量尚未驗證。出口 auto 交由 Socat 解析，不保證最低延遲。IPv6 出站需要實際 IPv6 路由。

安裝器只安裝缺少的依賴及管理程式，保留原有服務和配置；不新增或啟動中轉端口，不修改防火牆、DNS、V2bX 或 BBR。未知或自行修改的管理器會拒絕覆蓋。安裝期間的套件管理操作、突然斷電或 SIGKILL 不保證可完整回滾。

## 跨 VPS 備份與還原

- 來源機選 12（全部）或 13（指定編號）；接收機先選 14。配對碼有效 300 秒，只交畀自己信任嘅另一部機；成功接收一次後關閉臨時服務。
- 接收機需可由來源機連入 TCP 38443；自動偵測公網 IP，NAT 或防火牆可能阻止直連。不會自動修改防火牆。
- 傳送採 TLS 1.3、一次性配對及加密封裝，無需 SSH 帳密。這只保護配置傳送，並不加密原有 Socat 中轉流量。
- 本機選 10 建立私人明文備份及 SHA256，選 11 以最新備份還原。備份含敏感目的地，勿公開。
- 本機備份還原保留完整固定編號索引；跨機配對採接收端編號，若端口設定衝突即拒絕覆寫。還原先預覽，按 Enter 確認才寫入；相同項目略過。
- 舊版升級若缺少 python3-cryptography，會拒絕更新並保留舊管理器；先於維護時段安裝該依賴再重試。新安裝可自動補齊依賴。

新版完整管理器原始碼：[v1.2.3](releases/v1.2.3/source/)。歷史管理器原始碼：[v1.2.0 基礎來源](releases/v1.2.0/source/) 加 [v1.2.1 選單及升級修改](releases/v1.2.1/source/release_manager.py)。根目錄 `socat-manager-dual` 保留 v1.1.16 歷史原始碼；新版安裝器內嵌同源單檔 zipapp。v1.2.1 已通過 177 項本機測試，實際新版 VPS 升級仍待用戶驗收。

## 設定與備份

| 位置 | 用途 |
| --- | --- |
| `/usr/local/sbin/socat-manager-dual` | 雙棧管理器 |
| `/etc/bens-socat-dual/` | 中轉設定 |
| `/etc/bens-socat-dual/relay-ids.v1` | 固定編號索引 |
| `/etc/systemd/system/bens-socat-dual-*.service` | 中轉 systemd 服務 |
| `/var/backups/bens-socat-dual/` | 備份及 SHA256 |

請勿上傳實際設定、私鑰、密碼、Token、機密端口或備份。雙棧監聽可暴露於所有介面，新增服務前須核對防火牆及下游存取控制。個別服務停止、重啟、變更或刪除會影響連線；在維護時段執行。

**注意：** 互動啟動可自動更新管理器；GitHub 的正式版本資訊會影響既有安裝的升級行為。使用 `--no-auto-update` 可暫停自動安裝。原有 TCP4 服務不受雙棧管理器管理，兩者獨立。

## 文件與舊版

- [雙棧一鍵安裝、完整版本紀錄及故障處理](DUAL-STACK.md)
- [舊版 TCP/IPv4 全自動安裝 v1.0.1](ONE-CLICK.md)
- [安全說明](SECURITY.md)
- [原版安裝器](relay2-socat-ssh-installer.sh) · [雙棧安裝器](install-dual.sh)

<details>
<summary>原版 TCP/IPv4 管理器及歷史維護說明</summary>

**純 SSH 終端版 Socat TCP/IPv4 中轉管理工具**。無網站、Nginx、Docker、資料庫、Web API 或 XBoard 依賴。

> 此儲存庫保存 2026-11-19 在日本 `relay2` 使用的 SSH 安裝腳本及由該安裝腳本生成的管理程式版本。它是一份**程式碼備份**，不是伺服器即時設定同步，亦不會自動修改任何 VPS。

### IPv4 + IPv6 雙棧通用安裝（Installer v1.1.16）

獨立雙棧管理器及全自動安裝方式：[Dual Stack 一鍵安裝](DUAL-STACK.md)。保留舊 TCP4 管理器與中轉服務。安裝後執行 `boos socat` 開啟雙棧管理選單；以後開啟時自動升級，也可選擇 9「一鍵升級」。v1.1.16 保留已分配的固定中轉編號、保留舊版規則及加強安裝失敗回滾。僅管理雙棧工具自身建立的規則；舊 TCP4 管理器不受影響。

### 通用全自動一鍵安裝（v1.0.1）

任何符合系統要求的 VPS 都可使用，不預設 IP、域名、端口或地區。請參閱 [一鍵安裝及使用方法](ONE-CLICK.md)。新版 `install.sh` 保留原版安裝器及管理程式。

### 功能

- 新增 TCP/IPv4 中轉：本地 `0.0.0.0:PORT` → 目標 `HOST:PORT`。
- 列出由本工具管理的中轉和 systemd 狀態。
- 修改目的地（修改前備份，失敗時嘗試回復）。
- 啟動／停止／重新啟動個別中轉。
- 刪除指定中轉（刪除前備份）。
- 檢查本地監聽端口、查看 systemd 日誌、手動備份。
- 互動確認及 Dry Run 預覽。

**現時限制：只有 TCP/IPv4，未支援 UDP、IPv6、流量計數或自動健康切換。**

### 原始碼

| 檔案 | 用途 |
|---|---|
| `relay2-socat-ssh-installer.sh` | Debian 12+／Ubuntu 22.04+ 安裝及嵌入式 manager 安裝來源 |
| `socat-manager` | 從安裝腳本逐字抽出嘅 manager 原始碼；方便 GitHub 閱讀與審查 |
| `tests/check-source.sh` | 語法檢查及 manager／installer 內容一致性檢查 |
| `.github/workflows/check.yml` | GitHub Actions 自動語法及同步檢查 |
| `.gitignore` | 防止部分敏感檔案被加入 Git |

> **單一安裝來源提醒：** 原版安裝器會將內嵌 `MANAGER` 區塊寫成 `/usr/local/sbin/socat-manager`。如果修改獨立的 `socat-manager`，要同步更新安裝器內嵌區塊，否則再次安裝會用返舊版本。`tests/check-source.sh` 會檢查兩者一致。

### 安裝（Debian 12+／Ubuntu 22.04+）

版本檢查接受 Debian 12 或以上，以及 Ubuntu 22.04 或以上；需要 root 權限、systemd 及 apt-get。其他發行版不在支援範圍。

GitHub Actions 已在 Ubuntu 22.04、24.04、26.04 通過 Bash 語法、安裝器完整性及內嵌 manager 一致性檢查。這些檢查不代表已完成各系統版本的安裝或實際中轉連線驗收。

**操作前核對 VPS 身份，先備份及 Dry Run。** Repo 已包含原本安裝器；請先讀清楚程式碼。

```bash
# 只檢查，不修改
sudo bash relay2-socat-ssh-installer.sh --dry-run

# 核實結果後由操作者自行批准
sudo bash relay2-socat-ssh-installer.sh --install

# 開啟純 SSH 管理選單
sudo socat-manager

# 唯讀查看中轉列表
sudo socat-manager --list
```

正式安裝會執行 `apt-get update`、`apt-get install -y socat iproute2`，如舊 manager 存在會先備份，然後寫入 `/usr/local/sbin/socat-manager`。**安裝程序本身不會新增或啟動任何中轉端口**，不會修改防火牆、DNS、Nginx、XBoard。

### 中轉規則與儲存位置

| 位置 | 說明 |
|---|---|
| `/usr/local/sbin/socat-manager` | 已安裝管理程式 |
| `/etc/bens-socat-manager/` | 逐端口的中轉設定（**切勿上傳 GitHub**） |
| `/etc/systemd/system/bens-socat-*.service` | 管理器建立的 systemd units（實際端口及目的地可能敏感） |
| `/root/bens-socat-backups/` | 本機備份（**切勿上傳 GitHub**） |

建立個別轉發時，程式會預覽端口/目的地，並要求輸入 `YES`，才會寫入設定並啟用 `bens-socat-PORT.service`。

### 測試

```bash
bash tests/check-source.sh
```

### 安全與私隱

- 此儲存庫現已公開。歷史版本及 SECURITY.md 包含日本 relay2 VPS 的網域及公網 IP，任何人都可以查看。
- **請勿上傳** token、密碼、私人金鑰、`.env`、Komari 資料、正在用的系統設定、機密 IP 名單或 `/root` 備份。
- 此工具會於本機開啟 `0.0.0.0:PORT` TCP 監聽，新增前必須考慮防火牆和暴露面。
- GitHub 程式碼與 VPS 正在執行的配置互不自動同步；`git push` 或 GitHub 編輯**不會**自動部署。
- 個別 systemd service 的開始、停止、修改及刪除，可能影響連線；請於維護時段執行。

### 版本狀態

- `v1.0.0` 已發佈；main 已恢復完整安裝器，並保留 Debian 12+／Ubuntu 22.04+ 版本判斷。既有 v1.0.0 發佈內容未更新。
- main 的 GitHub Actions 原始碼檢查已通過；各系統版本的完整安裝及實際中轉連線仍待實機驗收。
- 尚未選擇開源授權；公開可見不代表已授予開源授權。


</details>
