# DownloadAnything

貼上 YouTube / Bilibili / X / Facebook / Threads（公開貼文） 連結 → 擷取 → 選擇影片/音訊/封面/字幕 → 下載。

- GUI：`run.bat`（或 `python app.py`）
- 需要登入的內容（X 敏感內容、私人 FB…）：GUI 底部「帳號登入」，會開真正的 Edge 視窗，支援 Google 等第三方登入。
- 登入資料存在 `%APPDATA%\DownloadAnything\cookies`（未加密，只在本機）。

## 給 AI 用（MCP）

```
claude mcp add download-anything -- python D:\Projects\DownloadAnything\mcp_server.py
```

Claude Desktop：在 `claude_desktop_config.json` 的 `mcpServers` 加入
`"download-anything": {"command": "python", "args": ["D:\Projects\DownloadAnything\mcp_server.py"]}`

工具：`extract_link`、`download`、`job_status`、`list_jobs`、`list_accounts`、`login`、`open_folder`

下載策略（GUI 右上「AI 下載前先問我」，或 `%APPDATA%\DownloadAnything\settings.json` 的 `download_policy`）：
- `auto`：AI 可直接開始下載
- `confirm`：伺服器透過 MCP elicitation 先問你；客戶端不支援詢問時一律拒絕

AI 沒有修改策略的工具；網址只接受支援的網站；檔案一律存到你設定的下載資料夾；cookie 內容不會回傳給 AI。

## 檔案
- `core.py` 核心（擷取/下載/登入/設定），`app.py` GUI，`mcp_server.py` MCP
- `bin/aria2c.exe` 大檔多連線加速（大於 8 MB 才用）

## 打包成 exe

```
powershell -ExecutionPolicy Bypass -File scripts\prepare_bin.ps1   # 把 aria2c / ffmpeg / node 複製到 bin\（不進版控）
python -m pip install pyinstaller
python -m PyInstaller --noconfirm DownloadAnything.spec
```
輸出 `dist\DownloadAnything\`：
- `DownloadAnything.exe`：GUI（無主控台視窗）
- `DownloadAnything-mcp.exe`：MCP 伺服器（`claude mcp add download-anything -- "<路徑>\DownloadAnything-mcp.exe"`）

注意：ffmpeg(full) 與 aria2 為 GPL，對外散布時需附授權文字/原始碼取得方式。
