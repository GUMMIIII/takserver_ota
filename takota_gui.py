#!/usr/bin/env python3
"""TAKOTA – window for takota.py (Windows, Linux, macOS).

Pick a folder with APKs or a zip archive, pick where the update repository goes, press Run.
All the work is done by takota.py next to this file; for servers and scripts use that
directly:  python3 takota.py build --help
"""
import os
import platform
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import takota

DARK_BG, HEADER_BG, BTN_BG, BTN_FG = "#1a1a2e", "#16213e", "#0f3460", "#e0e0e0"
LOG_BG, LOG_FG, GREEN, RED, CYAN, YELLOW = "#0d0d1a", "#d4d4d4", "#4caf50", "#ef5350", "#4fc3f7", "#ffb300"


class TakotaApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TAKOTA – ATAK update repository")
        self.configure(bg=DARK_BG)
        self.minsize(760, 560)
        self.source_var, self.out_var = tk.StringVar(), tk.StringVar()
        self.keep_var = tk.BooleanVar(value=False)
        self._running = False
        self._styles()
        self._build()

    def _styles(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("TFrame", background=DARK_BG)
        s.configure("TLabel", background=DARK_BG, foreground="#c0c0c0")
        s.configure("TCheckbutton", background=DARK_BG, foreground="#c0c0c0")
        s.configure("TLabelframe", background=DARK_BG, foreground="#7090b0")
        s.configure("TLabelframe.Label", background=DARK_BG, foreground="#7090b0")
        s.configure("TEntry", fieldbackground=LOG_BG, foreground=LOG_FG, insertcolor="#ffffff")
        s.configure("TButton", background=BTN_BG, foreground=BTN_FG, padding=5)
        s.map("TButton", background=[("active", "#1a4a80"), ("disabled", "#2a2a3a")], foreground=[("disabled", "#666")])
        s.map("TCheckbutton", background=[("active", DARK_BG)])

    def _build(self):
        head = tk.Frame(self, bg=HEADER_BG, pady=14)
        head.pack(fill=tk.X)
        tk.Label(head, text="TAKOTA", bg=HEADER_BG, fg=CYAN, font=("Helvetica", 20, "bold")).pack()
        tk.Label(head, text="ATAK update repository  ·  product.inf + product.infz  ·  v" + takota.__version__,
                 bg=HEADER_BG, fg="#607080", font=("Helvetica", 9)).pack()

        cfg = ttk.LabelFrame(self, text=" What and where ", padding=(12, 8))
        cfg.pack(fill=tk.X, padx=16, pady=(14, 6))
        cfg.columnconfigure(1, weight=1)
        ttk.Label(cfg, text="Plugins:").grid(row=0, column=0, sticky=tk.W, padx=(0, 10))
        ttk.Entry(cfg, textvariable=self.source_var).grid(row=0, column=1, sticky=tk.EW)
        b = ttk.Frame(cfg)
        b.grid(row=0, column=2, padx=(6, 0))
        ttk.Button(b, text="Folder…", command=self._pick_folder).pack(side=tk.LEFT)
        ttk.Button(b, text="Zip…", command=self._pick_zip).pack(side=tk.LEFT, padx=(4, 0))
        ttk.Label(cfg, text="Output folder:").grid(row=1, column=0, sticky=tk.W, padx=(0, 10), pady=(8, 0))
        ttk.Entry(cfg, textvariable=self.out_var).grid(row=1, column=1, sticky=tk.EW, pady=(8, 0))
        ttk.Button(cfg, text="Browse…", command=self._pick_out).grid(row=1, column=2, sticky=tk.W, padx=(6, 0), pady=(8, 0))
        ttk.Label(cfg, text="Empty with a folder of APKs: the repository is written into that folder. "
                            "Otherwise the output folder is replaced as a whole.",
                  wraplength=700, foreground="#708090").grid(row=2, column=0, columnspan=3, sticky=tk.W, pady=(8, 0))
        ttk.Checkbutton(cfg, text="Keep what the output folder already offers and add to it",
                        variable=self.keep_var).grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(6, 0))

        box = ttk.LabelFrame(self, text=" Log ", padding=6)
        box.pack(fill=tk.BOTH, expand=True, padx=16, pady=6)
        self.log = scrolledtext.ScrolledText(box, height=14, font=("Consolas", 9), bg=LOG_BG, fg=LOG_FG, wrap=tk.WORD,
                                             state=tk.DISABLED, insertbackground="#ffffff")
        self.log.pack(fill=tk.BOTH, expand=True)
        for tag, colour in (("ok", GREEN), ("err", RED), ("warn", YELLOW)):
            self.log.tag_config(tag, foreground=colour)

        bar = ttk.Frame(self)
        bar.pack(fill=tk.X, padx=16, pady=(0, 10))
        self.run_btn = ttk.Button(bar, text="▶  Run", command=self._run, width=12)
        self.run_btn.pack(side=tk.LEFT)
        ttk.Button(bar, text="Clear log", command=self._clear).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bar, text="Open output folder", command=self._open).pack(side=tk.RIGHT)
        self.status = tk.StringVar(value="%s %s  |  Python %s" % (platform.system(), platform.machine(), sys.version.split()[0]))
        tk.Label(self, textvariable=self.status, anchor=tk.W, bg=LOG_BG, fg="#506070", font=("Consolas", 8)).pack(fill=tk.X, side=tk.BOTTOM)

    # The work runs in a second thread; everything that touches a widget goes through after().
    def _say(self, text, tag=""):
        def put():
            self.log.config(state=tk.NORMAL)
            self.log.insert(tk.END, text + "\n", tag)
            self.log.see(tk.END)
            self.log.config(state=tk.DISABLED)
        self.after(0, put)

    def _clear(self):
        self.log.config(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.config(state=tk.DISABLED)

    def _pick_folder(self):
        d = filedialog.askdirectory(title="Folder with APK files")
        if d:
            self.source_var.set(d)

    def _pick_zip(self):
        f = filedialog.askopenfilename(title="Zip archive with APK files", filetypes=[("Zip archive", "*.zip"), ("All files", "*.*")])
        if f:
            self.source_var.set(f)
            if not self.out_var.get().strip():
                self.out_var.set(os.path.join(os.path.dirname(f), "update"))

    def _pick_out(self):
        d = filedialog.askdirectory(title="Output folder (is replaced as a whole)")
        if d:
            self.out_var.set(d)

    def _target(self):
        return self.out_var.get().strip() or self.source_var.get().strip()

    def _run(self):
        if self._running:
            return
        source, out = self.source_var.get().strip(), self.out_var.get().strip() or None
        if not source:
            messagebox.showerror("Missing", "Choose a folder with APKs or a zip archive first.")
            return
        if out is None and not os.path.isdir(source):
            messagebox.showerror("Missing", "Choose an output folder (only a folder of APKs can do without one).")
            return
        if out and os.path.isdir(out) and os.listdir(out) and not messagebox.askokcancel(
                "Replace folder", "Everything in\n%s\nis replaced by the new repository%s.\n\nContinue?"
                % (out, " (APKs offered there are kept)" if self.keep_var.get() else "")):
            return
        self._running = True
        self.run_btn.config(state=tk.DISABLED, text="Running…")
        self._clear()
        keep = self.keep_var.get()

        def work():
            try:
                summary = takota.build([source], out, keep, self._say)
                for kind in ("dropped", "skipped"):
                    for e in summary[kind]:
                        self._say("%s: %s – %s" % (kind, e["file"], e["reason"]), "warn")
                self._say("Done: %d product(s) in %s" % (len(summary["products"]), summary["out"]), "ok")
                result = "Repository written — copy the folder's content to the server."
            except (takota.ApkError, OSError) as e:
                self._say("Failed: %s" % e, "err")
                result = "Failed — see the log."

            def done():
                self._running = False
                self.run_btn.config(state=tk.NORMAL, text="▶  Run")
                self.status.set(result)
            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _open(self):
        folder = self._target()
        if not os.path.isdir(folder):
            return
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])


def main():
    TakotaApp().mainloop()


if __name__ == "__main__":
    main()
