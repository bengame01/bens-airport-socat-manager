# BOOS Socat SSH Manager v1.2.2-dev.2 — 接收機固定編號

獨立測試候選，基底為 v1.2.1（2dfef88a34974fce624efeb2bacbe5c36cf0e7ce）。不取代正式安裝器、更新 manifest 或歷史版本；不部署 VPS。

## 規則
- 第 14 項接收配對採接收機固定編號；相同端口、完全相同轉發規則及開機自啟狀態，跳過且不修改接收機運行狀態。不同自啟狀態或目標設定拒絕，不覆蓋。原有服務不重啟。
- 只匯入已選中轉。不複製來源未選取／已取消的編號索引。新端口在接收機索引末尾分配；如該端口有接收機原有保留編號，沿用。
- 非管理服務佔用端口、未知設定或其他核對失敗，整批拒絕。在確認執行路徑，重複項目全部跳過時不建立還原交易或寫入設定。
- 第 11 項本機備份還原仍使用原來嚴格索引策略。新交易 journal 明確記錄編號策略；舊 journal 仍按原算法核對。TLS 1.3 配對及 manifest 格式不變。
- 只提供 RC：即使改名成正式管理器，入口仍不允許 production apply 或自動升級。正式版發布需要另行審核並驗收。

## 選單導覽
- 主選單 `0. 返回選單`：返回 Toolkit；`00. 退出`：退出整套工具。Toolkit v1.0.6 測試分支透過 BOOS_TOOLKIT_NAV 傳遞導覽模式；獨立運行時兩者正常結束。原有安裝器、服務和資料不變。

## 隔離測試（在開發機 checkout 執行）
需要 Python 3、cryptography。無需 root、systemd 或外部網絡。

```bash
python3 -B dev/pairing-local-ids/test_pairing.py
```

18 項測試涵蓋重複編號、本機新編號、未選/歷史索引、保留編號、配置和自啟衝突、監聽端口衝突、模擬交易與回滾、舊交易恢復、新交易崩潰恢復、全跳過無寫入、RC 唯讀，以及旧版 sender 源碼對新版 receiver 的本機 loopback TLS 配對。未在正式 VPS 驗證。

本機生成獨立候選（須指定未存在的目錄，父目錄已存在）：

```bash
python3 -B dev/pairing-local-ids/build_rc.py /tmp/boos-socat-pairing-rc
python3 /tmp/boos-socat-pairing-rc.pyz --version
```

構建器驗證官方基底每個 Git blob SHA，複製並精確替換受影響程式，不修改既有 release。不要以此 zipapp 覆蓋正式服務。正式版自動升級清單保持原狀。
