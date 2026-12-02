# 記帳分析與憑證核對系統 (Expense Tracker & Receipt Reconciliation)

整合 Google 試算表《記帳表單 (回覆)》的繁體中文個人記帳分析與 Email 憑證核對網站。

## 線上網站（GitHub Pages）

- 網址：`https://alex113607004-cmyk.github.io/expense-tracker/`
- 支援功能：
  - **多維度篩選**：自訂日期範圍與快捷區間（本月／上月／近30天／近90天／今年／全部）、支出類型、支付方式、核對狀態與關鍵字搜尋。
  - **視覺化統計**：篩選總支出與佔比、筆數與平均單筆、最高單筆、支出類型／支付方式甜甜圈圖（點擊可交叉篩選）、每日／每週／每月趨勢圖、明細表排序與 UTF-8 BOM CSV 匯出。
  - **Email 憑證核對**：支援貼上或上傳 `.eml`／`.txt`／`.html`／`.json`（自動解析台灣電子發票字軌、民國年日期、數位收據與台灣銀行刷卡通知末四碼），計算 0–100 加權比對分數並支援確認／拒絕／解除配對／現金批次免核對。
  - **試算表自動更新**：點擊網站右上角「**自動同步設定**」，貼上 Google 試算表「發佈到網路（CSV）」連結或 Apps Script JSON 連結，即可每 30 秒自動拉取最新記帳紀錄。

### 如何在 Google 試算表啟用即時自動同步（免費、不需後端伺服器）

1. 開啟您的 Google 試算表《記帳表單 (回覆)》。
2. 點擊上方選單：**檔案 → 共用 → 發佈到網路**。
3. 選擇工作表 **`表單回覆 1`**，格式選擇 **逗號分隔值 (.csv)**，點擊「發佈」並複製產生的連結。
4. 打開線上網站右上角的「**自動同步設定**」，貼上該連結並儲存，每當有新的一筆記帳表單回覆時，網站即會自動更新！

## 全端版本（FastAPI + SQLite + React + IMAP/Gmail 同步）

本儲存庫亦包含完整全端原始碼（`backend/` 與 `frontend/`）及 `Dockerfile`，適合部署至 Render / Railway / Google Cloud Run 或個人電腦執行：

```bash
# 使用 Docker 一鍵啟動
docker build -t expense-tracker .
docker run -p 8000:8000 -v $(pwd)/data:/app/data expense-tracker
```
