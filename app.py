"""DownloadAnything - paste links (YouTube / Bilibili / X / Facebook / Threads ...), extract, pick, download.

Flow: paste links -> 擷取 -> every link expands into rows (video / audio / cover image /
subtitles). Nothing downloads until you press a download button (unless you switch on 自動下載).
Run:  python app.py
"""
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import core
from core import SITES, cookie_file, find_urls

KIND_LABEL = {"video": "影片", "audio": "音訊", "image": "圖片", "sub": "字幕"}
MAX_LINKS = 30


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("DownloadAnything")
        self.geometry("900x680")
        self.minsize(720, 500)
        self.msgs: queue.Queue = queue.Queue()
        self.jobs: queue.Queue = queue.Queue()
        self.out_dir = tk.StringVar(value=core.load_settings()["out_dir"])
        self.auto = tk.BooleanVar(value=False)
        self.compat = tk.BooleanVar(value=core.load_settings()["prefer_compatible"])
        self.ai_confirm = tk.BooleanVar(value=core.load_settings()["download_policy"] == "confirm")
        self.rows: list[dict] = []
        self.suggested: str | None = None
        self.dismissed: set[str] = set()
        self.last_clip = ""
        self._build()
        threading.Thread(target=self._download_worker, daemon=True).start()
        self.after(100, self._drain)
        self.after(800, self._poll_clipboard)

    # ================= UI =================
    def _build(self):
        pad = {"padx": 14, "pady": 5}
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="連結下載（影片 / 圖片 / 音訊 / 字幕）", font=("", 14, "bold")).pack(side="left")
        ttk.Checkbutton(top, text="自動下載（擷取後直接下載影片）", variable=self.auto).pack(side="right")
        ttk.Checkbutton(top, text="AI 下載前先問我", variable=self.ai_confirm,
                        command=lambda: core.save_settings(download_policy="confirm" if self.ai_confirm.get() else "auto")
                        ).pack(side="right", padx=12)

        # clipboard suggestion (never acts by itself)
        self.banner = tk.Frame(self, bg="#fff4cc")
        self.banner_lbl = tk.Label(self.banner, bg="#fff4cc", anchor="w")
        self.banner_lbl.pack(side="left", fill="x", expand=True, padx=8, pady=6)
        ttk.Button(self.banner, text="忽略", command=self._ignore_suggestion).pack(side="right", padx=4)
        ttk.Button(self.banner, text="貼入輸入框", command=self._accept_suggestion).pack(side="right")
        self.banner_anchor = ttk.Frame(self)  # keeps banner position stable
        self.banner_anchor.pack(fill="x")

        box = ttk.Frame(self)
        box.pack(fill="x", **pad)
        self.text = tk.Text(box, height=4, wrap="word", font=("", 10))
        self.text.pack(side="left", fill="x", expand=True)
        side = ttk.Frame(box)
        side.pack(side="left", padx=(8, 0), fill="y")
        ttk.Button(side, text="貼上", command=self._paste).pack(fill="x")
        ttk.Button(side, text="清除", command=lambda: self.text.delete("1.0", "end")).pack(fill="x", pady=(4, 0))

        self.btn_extract = ttk.Button(self, text="擷取", command=self._extract)
        self.btn_extract.pack(ipadx=40, ipady=3, pady=2)

        bar = ttk.Frame(self)
        bar.pack(fill="x", **pad)
        self.summary = ttk.Label(bar, text="貼上連結（每行一個，最多 30 個）後按「擷取」")
        self.summary.pack(side="left")
        ttk.Button(bar, text="全部下載", command=lambda: self._download_rows(self.rows)).pack(side="right")
        ttk.Button(bar, text="僅下載影片", command=lambda: self._download_rows([r for r in self.rows if r["spec"]["kind"] == "video"])).pack(side="right", padx=6)
        ttk.Button(bar, text="下載勾選", command=lambda: self._download_rows([r for r in self.rows if r["check"].get()])).pack(side="right")
        ttk.Button(bar, text="清空清單", command=self._clear).pack(side="right", padx=6)

        # scrollable result list
        wrap = ttk.Frame(self, relief="groove", borderwidth=1)
        wrap.pack(fill="both", expand=True, **pad)
        self.canvas = tk.Canvas(wrap, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.list_frame = ttk.Frame(self.canvas)
        self.list_frame.columnconfigure(1, weight=1)
        win = self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.list_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(win, width=e.width))
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))

        foot = ttk.Frame(self)
        foot.pack(fill="x", **pad)
        ttk.Label(foot, text="下載位置").pack(side="left")
        ttk.Entry(foot, textvariable=self.out_dir).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(foot, text="更改資料夾", command=self._pick_dir).pack(side="left")
        ttk.Button(foot, text="開啟資料夾", command=self._open_dir).pack(side="left", padx=6)
        ttk.Button(foot, text="帳號登入", command=self._open_accounts).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(foot, text="相容格式(H.264)", variable=self.compat,
                        command=lambda: core.save_settings(prefer_compatible=self.compat.get())).pack(side="left", padx=(8, 0))

        self.status = ttk.Label(self, text="就緒")
        self.status.pack(anchor="w", padx=14, pady=(0, 6))

    def _add_row(self, spec, title, options):
        r = len(self.rows)
        f = self.list_frame
        check = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, variable=check).grid(row=r, column=0, padx=(6, 2), pady=3)
        ttk.Label(f, text=f"[{KIND_LABEL[spec['kind']]}] {title}", anchor="w").grid(row=r, column=1, sticky="ew", padx=4)
        opt = tk.StringVar(value=options[0] if options else "")
        if options:
            ttk.Combobox(f, textvariable=opt, values=options, state="readonly", width=16).grid(row=r, column=2, padx=4)
        state = ttk.Label(f, text="", width=18, anchor="w")
        state.grid(row=r, column=3, padx=4)
        row = {"spec": spec, "opt": opt, "check": check, "state": state, "path": None}
        row["btn"] = ttk.Button(f, text="下載", width=6, command=lambda: self._download_rows([row]))
        row["btn"].grid(row=r, column=4, padx=(4, 8))
        self.rows.append(row)
        return row

    def _update_summary(self):
        n = {k: 0 for k in KIND_LABEL}
        for r in self.rows:
            n[r["spec"]["kind"]] += 1
        parts = [f"{n[k]} 個{KIND_LABEL[k]}" for k in KIND_LABEL if n[k]]
        self.summary.configure(text=f"共 {len(self.rows)} 個項目（{' · '.join(parts)}）" if self.rows else "沒有項目")

    def _clear(self):
        for w in self.list_frame.winfo_children():
            w.destroy()
        self.rows.clear()
        self._update_summary()

    # ================= clipboard =================
    def _poll_clipboard(self):
        try:
            clip = self.clipboard_get()
        except tk.TclError:
            clip = ""
        if clip != self.last_clip:
            self.last_clip = clip
            have = set(find_urls(self.text.get("1.0", "end")))
            for u in find_urls(clip):
                if core.is_supported(u) and u not in have and u not in self.dismissed:
                    self.suggested = u
                    self.banner_lbl.configure(text=f"剪貼簿偵測到連結：{u[:90]}")
                    self.banner.pack(fill="x", before=self.banner_anchor)
                    break
        self.after(800, self._poll_clipboard)

    def _accept_suggestion(self):
        if self.suggested:
            self._append_url(self.suggested)
        self.suggested = None
        self.banner.pack_forget()

    def _ignore_suggestion(self):
        if self.suggested:
            self.dismissed.add(self.suggested)
        self.suggested = None
        self.banner.pack_forget()

    def _append_url(self, url):
        cur = self.text.get("1.0", "end").strip()
        if url in cur.split():
            return
        self.text.insert("end", ("\n" if cur else "") + url)

    def _paste(self):
        try:
            for u in find_urls(self.clipboard_get()):
                self._append_url(u)
        except tk.TclError:
            pass

    # ================= extract =================
    # ================= account login =================
    def _open_accounts(self):
        win = tk.Toplevel(self)
        win.title("帳號登入")
        win.geometry("420x230")
        win.transient(self)
        ttk.Label(win, text="部分內容（X 的敏感/成人影片、私人 Facebook 影片、Bilibili 高畫質）\n需要登入才能下載。登入一次即可，資料只存在你的電腦。",
                  justify="left").pack(anchor="w", padx=14, pady=10)
        self._acct_labels = {}
        for site in SITES:
            r = ttk.Frame(win)
            r.pack(fill="x", padx=14, pady=3)
            ttk.Label(r, text=site, width=10).pack(side="left")
            lbl = ttk.Label(r, width=10)
            lbl.pack(side="left")
            self._acct_labels[site] = lbl
            ttk.Button(r, text="登入", command=lambda s=site: self._login(s)).pack(side="left", padx=4)
            ttk.Button(r, text="登出", command=lambda s=site: self._logout(s)).pack(side="left")
        self._refresh_accounts()

    def _refresh_accounts(self):
        for site, lbl in getattr(self, "_acct_labels", {}).items():
            try:
                lbl.configure(text="✔ 已登入" if cookie_file(site).exists() else "未登入")
            except tk.TclError:
                pass

    def _login(self, site):
        proc = core.start_login(site)
        self.status.configure(text=f"請在彈出的視窗登入 {site}…")

        def wait():
            proc.wait()
            self.msgs.put(("login_done", site))
        threading.Thread(target=wait, daemon=True).start()

    def _logout(self, site):
        cookie_file(site).unlink(missing_ok=True)
        self._refresh_accounts()

    def _extract(self):
        urls = list(dict.fromkeys(find_urls(self.text.get("1.0", "end"))))[:MAX_LINKS]
        if not urls:
            messagebox.showinfo("提示", "請先貼上連結")
            return
        self.btn_extract.configure(state="disabled")
        self._clear()
        threading.Thread(target=self._extract_worker, args=(urls, core.base_opts()), daemon=True).start()

    def _extract_worker(self, urls, opts):
        for i, url in enumerate(urls, 1):
            self.msgs.put(("status", f"擷取中 {i}/{len(urls)}：{url[:70]}"))
            try:
                for g in core.extract(url, opts):
                    self.msgs.put(("info", g))
            except Exception as e:  # noqa: BLE001
                self.msgs.put(("fail", (url, str(e).splitlines()[-1][:120])))
        self.msgs.put(("extract_done", None))

    def _show_info(self, g):
        title = g["title"][:70]
        new = [self._add_row({**g, "kind": k}, title, [] if k == "image" else g["options"][k])
               for k in core.KINDS if g["options"][k]]
        self._update_summary()
        if self.auto.get():
            self._download_rows([r for r in new if r["spec"]["kind"] == "video"])

    # ================= download (explicit) =================
    def _download_rows(self, rows):
        rows = [r for r in rows if r["state"].cget("text") in ("", "✖ 失敗") or r["state"].cget("text").startswith("✖")]
        if not rows:
            self.status.configure(text="沒有可下載的項目")
            return
        out = self.out_dir.get()
        for r in rows:
            r["state"].configure(text="排隊中")
            self.jobs.put((r, out))

    def _download_worker(self):
        while True:
            row, out_dir = self.jobs.get()
            self._do_download(row, out_dir)

    def _do_download(self, row, out_dir):
        spec, choice = row["spec"], row["opt"].get()
        state = lambda s: self.msgs.put(("rowstate", (row, s)))  # noqa: E731

        def progress(p):
            if p["phase"] == "preparing":
                state("準備中…")
            elif p["phase"] == "downloading":
                state(f"下載中 {p['pct']:.0f}%" if p["pct"] is not None else "下載中")
                spd, eta = p["speed"], p["eta"]
                spd_s = f"{spd / 1048576:.1f} MB/s" if spd else "-"
                eta_s = f"{int(eta) // 60}:{int(eta) % 60:02d}" if eta is not None else "-"
                self.msgs.put(("status", f"速度 {spd_s}  剩餘 {eta_s}"))
            else:
                state("處理中…")

        try:
            state("開始…")
            path = core.download(spec, spec["kind"], choice, out_dir, progress)
            self.msgs.put(("rowdone", (row, path)))
            state("✔ 完成")
        except Exception as e:  # noqa: BLE001
            self.msgs.put(("log", f"失敗 {spec['title']}：{str(e).splitlines()[-1]}"))
            state("✖ 失敗")

    # ================= misc =================
    def _pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get())
        if d:
            self.out_dir.set(d)
            core.save_settings(out_dir=d)

    def _reveal(self, row):
        """Open Explorer with the finished file selected (falls back to the download folder)."""
        p = row.get("path")
        if p and Path(p).exists() and sys.platform == "win32":
            subprocess.Popen(["explorer", f"/select,{Path(p)}"])
        else:
            self._open_dir()

    def _open_dir(self):
        Path(self.out_dir.get()).mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            subprocess.Popen(["explorer", self.out_dir.get()])

    def _drain(self):
        try:
            while True:
                kind, val = self.msgs.get_nowait()
                if kind == "info":
                    self._show_info(val)
                elif kind == "fail":
                    url, err = val
                    site = core.needs_login_hint(url, err)
                    if site:
                        if messagebox.askyesno("可能需要登入", f"這個內容可能需要登入 {site}（例如成人/敏感/私人內容）。\n\n現在登入嗎？登入後請再按一次「擷取」。"):
                            self._login(site)
                    else:
                        messagebox.showwarning("擷取失敗", f"{url}\n\n{err}")
                elif kind == "login_done":
                    self._refresh_accounts()
                    self.status.configure(text=f"{val} 已登入" if cookie_file(val).exists() else f"{val} 尚未登入")
                elif kind == "extract_done":
                    self.btn_extract.configure(state="normal")
                    self.status.configure(text="擷取完成" if self.rows else "沒有擷取到任何項目")
                elif kind == "rowdone":
                    row, path = val
                    row["path"] = path
                    row["btn"].configure(text="開啟", command=lambda r=row: self._reveal(r))
                elif kind == "rowstate":
                    row, s = val
                    row["state"].configure(text=s)
                elif kind in ("status", "log"):
                    self.status.configure(text=val)
        except queue.Empty:
            pass
        self.after(100, self._drain)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--login":
        core.login_window(sys.argv[2])
    else:
        App().mainloop()
