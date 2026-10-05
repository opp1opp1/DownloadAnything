r"""Smoke test: drive the MCP server like a real client (extract -> download video + mp3 -> job_status).

  python tests/smoke_mcp.py                      # python mcp_server.py
  python tests/smoke_mcp.py dist\DownloadAnything\DownloadAnything-mcp.exe   # the packaged one

Downloads to a temp folder (your settings.json out_dir is restored afterwards). Needs internet.
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import core  # noqa: E402

URL = "https://www.youtube.com/watch?v=B3N315miwUw"  # ~15 MB at 480p: exercises aria2 + ffmpeg
THREADS_URL = "https://www.threads.com/@chris/post/C-otkcqKKSz"
OUT = os.path.join(tempfile.gettempdir(), "smoke_mcp_out")


def j(res):
    return json.loads(res.content[0].text)


async def wait(s, job_id):
    states = []
    for _ in range(180):
        await asyncio.sleep(1)
        st = j(await s.call_tool("job_status", {"job_id": job_id}))
        if not states or states[-1] != st["state"]:
            states.append(st["state"])
        if st["state"] in ("done", "failed"):
            return st, states
    return st, states


async def main(server_cmd, server_args):
    old = core.load_settings()
    core.save_settings(out_dir=OUT, download_policy="auto")
    failures = 0
    try:
        params = StdioServerParameters(command=server_cmd, args=server_args, env={**os.environ, "DA_DOWNLOAD_POLICY": "auto"})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = [t.name for t in (await s.list_tools()).tools]
                print("tools:", names)
                bad = j(await s.call_tool("extract_link", {"url": "http://evil.com/?x.com"}))
                print("reject bad url:", "OK" if bad.get("ok") is False else "FAIL")
                failures += bad.get("ok") is not False
                e = j(await s.call_tool("extract_link", {"url": URL}))
                print("extract:", "OK" if e.get("ok") else f"FAIL {e}")
                failures += not e.get("ok")
                for kind, choice in (("video", "480p-MP4"), ("audio", "MP3")):
                    d = j(await s.call_tool("download", {"url": URL, "kind": kind, "choice": choice}))
                    if not d.get("ok"):
                        print(kind, "FAIL", d); failures += 1; continue
                    st, states = await wait(s, d["job_id"])
                    ok = st["state"] == "done" and st.get("path") and os.path.getsize(st["path"]) > 0
                    print(f"{kind}: {'OK' if ok else 'FAIL'}  states={states}  {st.get('error') or ''}")
                    failures += not ok
                # Threads: someone else's public post, so it may disappear -> warn only, never fail the run
                t = j(await s.call_tool("extract_link", {"url": THREADS_URL}))
                if t.get("ok"):
                    d = j(await s.call_tool("download", {"url": THREADS_URL, "kind": "video"}))
                    st, states = await wait(s, d["job_id"]) if d.get("ok") else (d, [])
                    print("threads (optional):", "OK" if st.get("state") == "done" else f"WARN {st.get('error') or st}")
                else:
                    print("threads (optional): WARN", t.get("error"))
    finally:
        core.save_settings(out_dir=old["out_dir"], download_policy=old["download_policy"])
        shutil.rmtree(OUT, ignore_errors=True)
    print("RESULT:", "PASS" if not failures else f"{failures} FAILED")
    return failures


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else sys.executable
    args = [] if len(sys.argv) > 1 else [str(ROOT / "mcp_server.py")]
    sys.exit(1 if asyncio.run(main(cmd, args)) else 0)
