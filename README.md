# coolToReminder

這是一個用 Python 撰寫的 CLI 工具，透過 `ntucool` 將 NTU COOL 有截止日的作業同步到 Microsoft To Do，並自動設定提醒。

支援增量同步，如果 Canvas 上的作業資訊（例如截止日期）有變更，這個工具會自動在 To Do 中更新對應的任務。

## 特色
- 支援增量同步（不重複新增任務）
- 自動設定提醒時間
- 每筆待辦都附上 COOL 作業頁連結
- 自動將已繳交的作業標為完成
- 背景定時執行（透過 Linux systemd）
- 使用 Device Code Flow，適用於無圖形介面的伺服器與工作站

---

## 快速開始 (Windows 本地測試)

### 1. 安裝環境

安裝 Python 3.8 以上版本，並依照上游說明安裝提供 `cool` 指令的 `ntucool`。本專案已用 `ntucool` v0.0.6 驗證。 [ntucool 安裝說明](https://github.com/kc0506/ntucool#install)

在 PowerShell 建立虛擬環境並安裝 Python 相依套件。

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. 設定檔

```powershell
Copy-Item .env.example .env
```

依下方 Azure App 註冊步驟填寫 `AZURE_CLIENT_ID` 和 `AZURE_TENANT_ID`。若 `cool` 不在 PATH 上，請將 `COOL_CLI_PATH` 設為執行檔的絕對路徑。

### 3. 初次認證

先登入 NTU COOL 並確認已登入的帳號，再執行 Microsoft 的裝置代碼登入。若 `cool.exe` 不在 PATH 上，請用 PowerShell 的 `&` 執行絕對路徑，例如 `& "C:\Tools\cool.exe" login`。

```powershell
cool login
cool whoami
.\venv\Scripts\python.exe main.py auth
```

終端機會顯示一組代碼和一個網址（例如 `https://microsoft.com/devicelogin`），請用瀏覽器打開該網址，輸入代碼並登入你的微軟帳號。成功後，Token 會自動快取存入本地的 `.token_cache.json`。

### 4. 執行同步

```powershell
.\venv\Scripts\python.exe main.py sync
```

同步會使用 `cool course list` 列出的有效課程，再透過 `cool assignment list` 和 `cool submission mine` 讀取作業及繳交狀態。同步範圍包括已過期的作業，限有截止日且已發布的作業。一般行事曆事件不在 CLI 的作業清單中。

預設同步到 Microsoft To Do 的「NTU Cool 作業」清單。可在 `.env` 用 `TODO_LIST_NAME` 更改清單名稱，或用 `REMINDER_MINUTES_BEFORE` 調整提醒提前時間（預設 60 分鐘）。

## 從 iCal 版本升級

1. 安裝 `ntucool`，並用原本同步的 NTU 帳號執行 `cool login`。
2. 在原本的 `.env` 設定 `COOL_CLI_PATH`，移除 `ICAL_FEED_URL`。保留既有的 Microsoft 設定與 `sync_state.json`。
3. 在專案目錄執行 `python main.py sync`。原有的作業會沿用既有 To Do 任務。曾因個別截止日產生不同識別碼的作業，會用待辦內的 COOL 連結對應回原作業。已同步的一般行事曆事件會留在 To Do。

---

## 遠端部署 (Ubuntu 24.04 VM)

1. SSH 進入你的 Ubuntu VM。
2. Clone 這個 Repo：
   ```bash
   git clone https://github.com/otaiwan1/coolToReminder.git /opt/coolToReminder
   cd /opt/coolToReminder
   ```
3. 設定環境：
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   # 編輯 .env 填入資料 (nano .env)
   ```
4. 以執行服務的 Linux 使用者安裝 `ntucool`。用 `command -v cool` 查出絕對路徑，並填到 `.env` 的 `COOL_CLI_PATH`。依 CLI 登入提示設定可在背景自動重新登入的方式，再完成 Microsoft 認證。 [ntucool 安裝說明](https://github.com/kc0506/ntucool#install)

   ```bash
   cool login
   cool whoami
   python main.py auth
   python main.py sync
   ```

5. 用以下指令建立並啟用 systemd 定時器。執行間隔由 `.env` 的 `SYNC_INTERVAL_MINUTES` 設定，預設 60 分鐘。
   ```bash
   sudo venv/bin/python main.py deploy
   ```
   查看排程及同步紀錄。
   ```bash
   systemctl list-timers "coolsync-$(id -un).timer"
   sudo journalctl -u "coolsync-$(id -un).service" -f
   ```

---

## Azure App 註冊步驟

由於 Microsoft Graph API 需要應用程式身分，你必須註冊一個自己的 Azure App：

1. 前往 [Azure Portal - App registrations](https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade) 並登入（使用你要存放 To Do 的那個微軟帳號）。
2. 點擊 **New registration**。
   - 名稱：`coolToReminder`
   - Supported account types：如果你用的是學校帳號，選 `Accounts in any organizational directory and personal Microsoft accounts`；如果是個人信箱，選 `Personal Microsoft accounts only`。
3. 註冊完成後，在 **Overview** 頁面複製 **Application (client) ID** 和 **Directory (tenant) ID**，貼到 `.env` 中。（如果上一題選了 Personal accounts，Tenant ID 在 `.env` 可以留空或填 `common`）。
4. 在左側選單點擊 **Authentication**。
   - 往下捲動找到 **Advanced settings** -> **Allow public client flows**，選 **Yes**。(非常重要，否則 Device Code Flow 會失敗)。
5. 在左側選單點擊 **API permissions**。
   - 點擊 **Add a permission** -> **Microsoft Graph** -> **Delegated permissions**。
   - 搜尋並勾選 `Tasks.ReadWrite`。
   - 點擊 **Add permissions**。
