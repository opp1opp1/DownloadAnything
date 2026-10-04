# Build:  python -m PyInstaller --noconfirm DownloadAnything.spec
# Output: dist\DownloadAnything\  with  DownloadAnything.exe (GUI, no console)  and  DownloadAnything-mcp.exe (MCP, console)
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [("bin", "bin")], [], []
for pkg in ("yt_dlp", "yt_dlp_ejs", "mcp", "websockets", "pydantic", "pydantic_core"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h


def analysis(script):
    return Analysis([script], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hiddenimports,
                    excludes=["matplotlib", "numpy", "pandas", "PIL", "scipy"])


a_gui = analysis("app.py")
a_mcp = analysis("mcp_server.py")
MERGE((a_gui, "app", "DownloadAnything"), (a_mcp, "mcp_server", "DownloadAnything-mcp"))

exe_gui = EXE(PYZ(a_gui.pure), a_gui.scripts, [], exclude_binaries=True, name="DownloadAnything", console=False)
exe_mcp = EXE(PYZ(a_mcp.pure), a_mcp.scripts, [], exclude_binaries=True, name="DownloadAnything-mcp", console=True)
COLLECT(exe_gui, a_gui.binaries, a_gui.datas, exe_mcp, a_mcp.binaries, a_mcp.datas,
        strip=False, upx=False, name="DownloadAnything")
