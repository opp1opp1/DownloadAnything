# Build the packaged app without fighting file locks.
#   1. PyInstaller builds into dist-next\ (nothing is using it)
#   2. (optional) -Test runs tests\smoke_mcp.py against the fresh MCP exe
#   3. tries to mirror dist-next\ -> dist\ ; if a running MCP exe locks dist\, says so and leaves dist\ as it was
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\build.ps1 [-Test]
param([switch]$Test)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

python -m PyInstaller --noconfirm --distpath dist-next DownloadAnything.spec | Out-Null
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
"built dist-next\DownloadAnything"

if ($Test) {
    python tests\smoke_mcp.py "dist-next\DownloadAnything\DownloadAnything-mcp.exe"
    if ($LASTEXITCODE -ne 0) { throw "smoke test failed - dist\ left untouched" }
}

$locked = $false
foreach ($f in "DownloadAnything-mcp.exe", "DownloadAnything.exe") {
    $p = "dist\DownloadAnything\$f"
    if (Test-Path $p) { try { [IO.File]::Open($p, "Open", "ReadWrite", "None").Close() } catch { $locked = $true } }
}
if ($locked) {
    "dist\ is locked by a running DownloadAnything (close the Claude chats that use the MCP, then re-run the robocopy line below)."
    'robocopy "dist-next\DownloadAnything" "dist\DownloadAnything" /MIR /R:1 /W:1 /NP /NFL /NDL'
} else {
    robocopy "dist-next\DownloadAnything" "dist\DownloadAnything" /MIR /R:1 /W:1 /NP /NFL /NDL | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE)" }
    "dist\DownloadAnything updated"
}
