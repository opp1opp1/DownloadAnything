# Copies the third-party tools that get bundled into bin\ (not versioned: they are big).
#   aria2c.exe  - winget install aria2.aria2
#   ffmpeg.exe (ffprobe is NOT bundled: yt-dlp falls back to ffmpeg) - winget install Gyan.FFmpeg
#   node.exe    - https://nodejs.org (yt-dlp needs a JS runtime for YouTube)
# NOTE: ffmpeg "full" and aria2 are GPL: if you distribute the build, ship their license texts / source offer.
$ErrorActionPreference = "Stop"
$bin = Join-Path $PSScriptRoot "..\bin"; New-Item -ItemType Directory -Force $bin | Out-Null
function Grab($name) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if (-not $cmd) { $f = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter $name -ErrorAction SilentlyContinue | Select-Object -First 1; $src = $f.FullName } else { $src = $cmd.Source }
    if (-not $src) { throw "$name not found - install it first (see header)" }
    Copy-Item $src (Join-Path $bin $name) -Force; "copied $name"
}
"aria2c.exe", "ffmpeg.exe", "node.exe" | ForEach-Object { Grab $_ }
