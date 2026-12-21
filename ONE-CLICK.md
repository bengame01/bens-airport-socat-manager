# Ben’s Airport Universal Socat 一鍵安裝 v1.0.1

通用中轉管理器，不綁定任何機器、地區、IP、域名或端口。適用於 systemd、APT 的 Debian 12+、Ubuntu 22.04+ VPS。

在目標 VPS 的 root SSH 執行（一鍵下載、SHA256 核對、語法檢查及安裝；不要求安裝確認輸入）：

```bash
(set -e; d=$(mktemp -d); trap 'rm -rf -- "$d"' EXIT; cd "$d"; curl -fsSL --retry 3 https://raw.githubusercontent.com/bengame01/bens-airport-socat-manager/main/install.sh -o install.sh; curl -fsSL --retry 3 https://raw.githubusercontent.com/bengame01/bens-airport-socat-manager/main/install.sh.sha256 -o install.sh.sha256; sha256sum -c install.sh.sha256; bash -n install.sh; bash install.sh --install)
```

需要 curl、Bash、SHA256 工具及正常 GitHub/套件源連線。安裝前自動預檢、安裝缺少的 Socat/iproute2，備份安裝來源。已有相同管理器則保持不變；如已有不同管理器則停止，不覆寫。現有中轉、V2bX、BBR、SSH、防火牆不修改。安裝失敗可能留下已安裝的依賴，這些套件不自動移除。SHA256 用於檔案完整性核對，不是數位簽章。

使用管理器：

```bash
socat-manager
socat-manager --list
```

安裝本身不建立中轉規則。新增時輸入本地 TCP 端口、目標域名或 IPv4、目標端口，預覽後確認。支援多組獨立 TCP/IPv4 systemd 服務、開機自啟、查詢、修改、停止、刪除及備份。未支援 UDP 或 IPv6，不自動開放防火牆，請確認下游服務有適當存取控制。

本地 Bash 語法、參數、內嵌管理器一致性和 SHA256 驗證通過；實際 VPS 安裝及連線尚未驗證。
