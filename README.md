# DownloadAnything

貼上 YouTube / Bilibili / X / Facebook / Threads（公開貼文）連結 → 擷取 → 選擇影片/音訊/封面/字幕 → 下載。
提供桌面 GUI，也提供 MCP 伺服器讓 Claude 等 AI 代為下載。

## 安裝（在新電腦上）

**系統需求**：Windows 10/11、Python 3.10+（安裝時勾選 *Add python.exe to PATH*）、Git。

```powershell
git clone https://github.com/opp1opp1/DownloadAnything.git
cd DownloadAnything
python -m pip install -r requirements.txt
```

**建議另外安裝的工具**（沒裝也能跑，但功能會受限）：

| 工具 | 用途 | 安裝 |
|------|------|------|
| ffmpeg | 合併影音、轉 MP3、嵌入字幕/封面（YouTube 高畫質必要） | `winget install Gyan.FFmpeg` |
| Node.js | YouTube 解析所需的 JS 執行環境 | `winget install OpenJS.NodeJS.LTS` |
| aria2 | 大檔多連線加速（>8 MB 才用，可省略） | `winget install aria2.aria2` |
| Microsoft Edge 或 Chrome | 「帳號登入」功能用 | Windows 內建 Edge |

程式會先找專案內的 `bin\`，找不到就用系統 PATH 上的版本。安裝完 winget 套件後請重開終端機。

## 使用 GUI

```powershell
.\run.bat          # 或：python app.py
```

`run.bat` 每次啟動會順便更新 yt-dlp（網站常改版，保持最新很重要）。

1. 貼上一個或多個連結 → 按擷取
2. 選擇要下載的項目：影片 / 音訊 / 封面 / 字幕
3. 按下載；進度會即時顯示，檔案存到你設定的下載資料夾

**需要登入的內容**（X 敏感內容、私人 Facebook 影片…）：GUI 底部「帳號登入」，會開真正的 Edge 視窗，支援 Google 等第三方登入。登入資料存在 `%APPDATA%\DownloadAnything\cookies`（未加密，只在本機，不會被上傳到 Git）。

## 給 AI 用（MCP）

Claude Code：

```powershell
claude mcp add download-anything -- python C:\路徑\DownloadAnything\mcp_server.py
```

Claude Desktop：在 `claude_desktop_config.json` 的 `mcpServers` 加入

```json
"download-anything": {"command": "python", "args": ["C:\\路徑\\DownloadAnything\\mcp_server.py"]}
```

工具：`extract_link`、`download`、`job_status`、`list_jobs`、`list_accounts`、`login`、`open_folder`

下載策略（GUI 右上「AI 下載前先問我」，或 `%APPDATA%\DownloadAnything\settings.json` 的 `download_policy`）：
- `auto`：AI 可直接開始下載
- `confirm`：伺服器透過 MCP elicitation 先問你；客戶端不支援詢問時一律拒絕

AI 沒有修改策略的工具；網址只接受支援的網站；檔案一律存到你設定的下載資料夾；cookie 內容不會回傳給 AI。

## 檔案

- `core.py` 核心（擷取/下載/登入/設定），`app.py` GUI，`mcp_server.py` MCP
- `scripts/` 打包用腳本，`tests/` 測試

## 打包成 exe（選用）

打包後可在沒有 Python 的電腦上直接執行。

```powershell
powershell -ExecutionPolicy Bypass -File scripts\prepare_bin.ps1   # 把 aria2c / ffmpeg / node 複製到 bin\（不進版控）
python -m pip install pyinstaller
python -m PyInstaller --noconfirm DownloadAnything.spec
```

輸出 `dist\DownloadAnything\`：
- `DownloadAnything.exe`：GUI（無主控台視窗）
- `DownloadAnything-mcp.exe`：MCP 伺服器（`claude mcp add download-anything -- "<路徑>\DownloadAnything-mcp.exe"`）

注意：ffmpeg(full) 與 aria2 為 GPL，對外散布時需附授權文字/原始碼取得方式。

## 常見問題

- **YouTube 下載失敗 / 沒有高畫質**：確認已裝 Node.js 與 ffmpeg，並重新執行 `run.bat` 更新 yt-dlp。
- **X / Facebook 顯示需要登入**：用 GUI 的「帳號登入」登入一次即可。
- **`python` 找不到**：重新安裝 Python 並勾選加入 PATH，或改用 `py app.py`。

## 使用須知

僅供下載你有權保存的內容，請遵守各網站的服務條款與當地著作權法。
