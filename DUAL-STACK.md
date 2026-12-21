# Ben’s Airport Universal Socat Dual Stack（Installer v1.1.15）

**通用 TCP 中轉管理器：IPv4 + IPv6。** 不綁定機器、地區、IP、域名或端口。Debian 12+ / Ubuntu 22.04+，需要 systemd、APT、curl。

## 全自動安裝（root SSH）

```bash
(set -e; d=$(mktemp -d); trap 'rm -rf -- "$d"' EXIT; cd "$d"; base=https://raw.githubusercontent.com/bengame01/bens-airport-socat-manager/main; curl -fsSL "$base/install-dual.sh" -o install-dual.sh; curl -fsSL "$base/install-dual.sh.sha256" -o install-dual.sh.sha256; sha256sum -c install-dual.sh.sha256; bash -n install-dual.sh; bash install-dual.sh)
```

安裝無需輸入設定；安裝器 v1.1.15 啟動 boos socat 時預設自動檢查及升級；只在互動選單啟動時進行，保留選項 9 手動升級。校驗失敗或無法完成升級則留在現有選單，可使用 boos socat --no-auto-update 暫時跳過自動安裝。升級成功重新開啟選單，不再連續自動升級。更新信任 GitHub repo，SHA256 不是獨立簽章。安裝器 v1.1.14 將選單 8 及對應提示改為「刪除中轉（唔要備份）」，操作不變。安裝器 v1.1.13 調整選單為 7 先備份刪除、8 No備份刪除、9 一鍵升級；更新通知同步提示 9。舊版升級時仍按舊版原有的 8，升級後使用 9。安裝器 v1.1.12 保留選單 7「刪除中轉（先備份）」，新增 9「刪除中轉（No備份）」。兩者皆先列出編號、核實選中規則、顯示目標並按 Enter 確認。選 9 不建立本次刪除備份，不刪除既有備份；可能失去本次配置的復原副本。選 8 仍為升級。安裝器 v1.1.11 遇到目標 DNS 解析失敗時，顯示重試、重填目標、改出口或取消選項，保留其他有效欄位；不更改系統 DNS，不跳過上游檢查。安裝器 v1.1.10 新增中轉逐欄即時驗證：輸入錯誤或端口已佔用就提示並重問原本欄位，保留前面已輸入的有效資料；入口、目標地址、目標端口及出口模式亦會即時驗證。安裝器 v1.1.9 修正 Ctrl+Z 暫停後仍持有管理鎖的問題；互動模式忽略 Ctrl+Z，請使用 0 或 Ctrl+C 退出。若舊程序已 Stopped，於原 SSH 執行 jobs -l，fg %編號 後 Ctrl+C，再開啟 boos socat；勿刪除鎖檔。安裝器 v1.1.8 所有中轉操作確認統一改為直接按 Enter，輸入其他內容即取消；刪除先顯示目標、斷線警告及備份，不必輸入 YES。安裝器 v1.1.7 修正更新資訊快取：先透過公開 GitHub API 查詢 main 最新提交 SHA，版本資訊與安裝器皆從同一確切提交下載；API 無法連接則顯示未能確認最新版本，不誤報已是最新版。安裝器 v1.1.6 成功完成時，最後兩行顯示「安裝完成」及「boos socat」。安裝器 v1.1.5 加入選單 8「檢查更新／一鍵升級」：啟動時唯讀檢查公開 GitHub 版本，顯示版本通知，不自動安裝。選 8 後如有新版本即下載版本專屬安裝器、核對 SHA256/版本/Bash 語法及執行已知版本備份升級，完成後自動重新開啟選單。不改現有中轉服務。若 GitHub 無法連接、校驗不符或版本資訊較舊則不執行升級。SHA256 與安裝檔同源，並非獨立簽章。安裝器 v1.1.4 在狀態、啟動、停止、重啟、刪除操作前先顯示經核實的中轉編號列表（本地端口、入口、目標、出口、狀態、開機自啟）。輸入編號 1、2、3… 選擇，0 或 Enter 取消。刪除前直接按 Enter 確認並備份；不會操作舊管理器的服務。v1.1.3 支援新增中轉時直接按 Enter 確認，輸入任何其他內容即取消。原 v1.1.2 增加 `boos socat` 啟動指令，直接開啟v1.1.4 雙棧管理選單，不更改中轉功能。舊指令 `socat-manager-dual` 仍可使用；如已有其他 `boos` 指令，安裝器拒絕覆寫或遮蔽。v1.1.1 將管理選單改為逐行顯示，與原 SSH 管理器版式一致。再次執行安裝指令可辨識原版 v1.1.0 的 SHA256或 v1.1.1 的 SHA256、備份並更新管理器本身，不重啟中轉或修改現有設定；遇到其他未知版本或自行修改過的管理器將拒絕覆蓋。只安裝缺少的 Socat、iproute2、Python 3 與獨立管理程式。保留原有 `socat-manager` 與所有規則；不改防火牆、DNS、V2bX、BBR，不啟動任何中轉。SHA256 只提供完整性核對，不是數位簽章。

```bash
boos socat
boos socat --list
```

選 1 新增中轉，依次選擇本地端口 (1024–65535)、入口 4 / 6 / dual、目標 IPv4 / IPv6 / 域名、目標端口 (1–65535)、出口 4 / 6 / auto，閱讀預覽後直接按 Enter 確認並開機自啟（輸入任何其他內容取消）。入口 dual 使用 TCP6-LISTEN 及 ipv6only=0 接受 IPv4 和 IPv6；IPv6 單棧使用 ipv6only=1。出口 auto 交由 Socat 解析，不保證選擇最低延遲或自動故障轉移。出站 IPv6 需要實際 IPv6 路由。雙棧監聽所有介面，需要自行確認防火牆和下游服務存取控制。

新版支援新增、列表、狀態、啟動、停止、重啟、刪除；可先備份再刪除／重新建立來變更目的地，現有 TCP4 管理器的修改功能未更動。每個端口獨立 systemd 自啟服務，同端口與現有服務衝突時停止。新增前檢查 DNS、本機 IPv6 及上游連通性，失敗嘗試回滾。備份與 SHA256 留在 /var/backups/bens-socat-dual/。也可唯讀預覽：

```bash
socat-manager-dual --dry-run 25000 dual 2001:db8::1 443 6
```

上述是文件示例地址，不是實際出口。UDP 未支援；未自動遷移舊端口或開放防火牆。實測：Python 語法、九種入口／出口組合、危險字符攔截、嵌入來源一致性、Bash 語法、SHA256 及本機 IPv4/IPv6 socket 測試通過；新版選單顯示、嵌入內容一致性、Bash/Python 語法及 SHA256 測試已通過；本地未安裝 Socat 或啟動實際 systemd 服務，仍需 VPS 實機部署驗證。
