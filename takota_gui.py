#!/usr/bin/env python3
"""TAKOTA – window for takota.py (Windows, Linux, macOS).

Pick a folder with APKs or a zip archive, pick where the update repository goes, press Run.
"Remove…" takes single products off the repository in the output folder again.
All the work is done by takota.py next to this file; for servers and scripts use that
directly:  python3 takota.py build --help
"""
import os
import platform
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import takota

DARK_BG, HEADER_BG, BTN_BG, BTN_FG = "#1a1a2e", "#16213e", "#0f3460", "#e0e0e0"
LOG_BG, LOG_FG, GREEN, RED, CYAN, YELLOW = "#0d0d1a", "#d4d4d4", "#4caf50", "#ef5350", "#4fc3f7", "#ffb300"


def read_index(folder):
    """What the repository in folder offers, from its product.inf: [{package, label, version, file, icon}].
    [] if there is no index."""
    try:
        with open(os.path.join(folder, "product.inf"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        cols = line.split(",")
        if line.startswith("#") or len(cols) < 8 or not cols[2]:
            continue
        out.append({"package": cols[2], "label": cols[3] or cols[2], "version": cols[4], "file": cols[6], "icon": cols[7]})
    return out


def other_files(folder, products):
    """Files in folder that are not part of the repository: they do not survive a removal (the folder is replaced)."""
    own = {"product.inf", "product.infz"} | {p["file"] for p in products} | {p["icon"] for p in products if p["icon"]}
    return sorted(f for f in os.listdir(folder) if f not in own)


class RemoveDialog(tk.Toplevel):
    """Pick the products to take off; self.chosen = their package names (None = cancelled)."""

    def __init__(self, parent, products):
        super().__init__(parent)
        self.title("Remove from the repository")
        self.configure(bg=DARK_BG)
        self.transient(parent)
        self.chosen, self.products = None, products
        ttk.Label(self, text="Select what ATAK should no longer be offered (Ctrl/Shift for several):",
                  padding=(12, 10, 12, 4)).pack(anchor=tk.W)
        frame = ttk.Frame(self, padding=(12, 0))
        frame.pack(fill=tk.BOTH, expand=True)
        self.list = tk.Listbox(frame, selectmode=tk.EXTENDED, height=min(16, max(4, len(products))), width=80,
                               bg=LOG_BG, fg=LOG_FG, selectbackground=BTN_BG, selectforeground="#ffffff",
                               font=("Consolas", 9), activestyle="none", exportselection=False)
        bar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.list.yview)
        self.list.config(yscrollcommand=bar.set)
        self.list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bar.pack(side=tk.RIGHT, fill=tk.Y)
        for p in products:
            self.list.insert(tk.END, "%s  %s  (%s)" % (p["label"], p["version"], p["package"]))
        buttons = ttk.Frame(self, padding=12)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Remove selected", command=self._ok).pack(side=tk.RIGHT, padx=(0, 8))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()
        self.list.focus_set()

    def _ok(self):
        picked = [self.products[i]["package"] for i in self.list.curselection()]
        if not picked:
            messagebox.showinfo("Nothing selected", "Select at least one product.", parent=self)
            return
        self.chosen = picked
        self.destroy()


class TakotaApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TAKOTA – ATAK update repository")
        self.configure(bg=DARK_BG)
        self.minsize(760, 560)
        self.source_var, self.out_var = tk.StringVar(), tk.StringVar()
        self.keep_var = tk.BooleanVar(value=False)
        self._running = False
        self._inbox = queue.Queue()        # the worker thread never touches a widget: it posts here
        self._styles()
        self._build()
        self._pump()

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
        self.remove_btn = ttk.Button(bar, text="Remove…", command=self._remove)
        self.remove_btn.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bar, text="Clear log", command=self._clear).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bar, text="Open output folder", command=self._open).pack(side=tk.RIGHT)
        self.status = tk.StringVar(value="%s %s  |  Python %s" % (platform.system(), platform.machine(), sys.version.split()[0]))
        tk.Label(self, textvariable=self.status, anchor=tk.W, bg=LOG_BG, fg="#506070", font=("Consolas", 8)).pack(fill=tk.X, side=tk.BOTTOM)

    # The work runs in a second thread. Tk must only be used from the main thread (on macOS a call
    # from elsewhere crashes the program), so the worker posts lines and its end into a queue that
    # the window empties every 50 ms.
    def _say(self, text, tag=""):
        self._inbox.put((text, tag))

    def _finish(self, result):
        self._inbox.put((None, result))

    def _pump(self):
        try:
            while True:
                text, tag = self._inbox.get_nowait()
                if text is None:                       # the worker is done; tag is the status line
                    self._busy(False)
                    self.status.set(tag)
                    continue
                self.log.config(state=tk.NORMAL)
                self.log.insert(tk.END, text + "\n", tag)
                self.log.see(tk.END)
                self.log.config(state=tk.DISABLED)
        except queue.Empty:
            pass
        self.after(50, self._pump)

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
        self._busy(True, "Running…")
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
            except Exception as e:                      # never leave the buttons switched off
                self._say("Failed: %s: %s" % (type(e).__name__, e), "err")
                result = "Failed — see the log."

            self._finish(result)

        threading.Thread(target=work, daemon=True).start()

    def _busy(self, busy, label=""):
        self._running = busy
        state = tk.DISABLED if busy else tk.NORMAL
        self.run_btn.config(state=state, text=label or "▶  Run")
        self.remove_btn.config(state=state)

    def _remove(self):
        """Take single products off the repository in the output folder (or the APK folder it was written into)."""
        if self._running:
            return
        folder = self._target()
        products = read_index(folder) if folder and os.path.isdir(folder) else []
        if not products:
            messagebox.showerror("No repository", "There is no repository (product.inf) in\n%s\n\n"
                                 "Choose the output folder of a repository first." % (folder or "– no folder chosen –"))
            return
        dialog = RemoveDialog(self, products)
        self.wait_window(dialog)
        if not dialog.chosen:
            return
        names = [p["label"] for p in products if p["package"] in dialog.chosen]
        extra = other_files(folder, products)
        text = "Take %d product(s) off the repository in\n%s?\n\n%s" % (len(names), folder, "\n".join("• " + n for n in names))
        if len(dialog.chosen) == len(products):
            text += "\n\nNothing is left then: the folder is removed."
        if extra:
            text += ("\n\nThe folder is rebuilt with only the remaining products. These other files in it will be gone:\n"
                     + ", ".join(extra[:8]) + (" …" if len(extra) > 8 else ""))
        if not messagebox.askokcancel("Remove", text, icon=messagebox.WARNING):
            return
        self._busy(True, "Removing…")
        self._clear()
        chosen = dialog.chosen

        def work():
            try:
                summary = takota.remove(folder, chosen, self._say)
                if summary["out"]:
                    self._say("Done: %d product(s) left in %s" % (len(summary["products"]), summary["out"]), "ok")
                    result = "Removed — copy the folder's content to the server."
                else:
                    self._say("Done: nothing left, the folder %s is removed" % folder, "ok")
                    result = "Removed — nothing is offered any more."
            except (takota.ApkError, OSError) as e:
                self._say("Failed: %s" % e, "err")
                result = "Failed — nothing changed, see the log."
            except Exception as e:                      # never leave the buttons switched off
                self._say("Failed: %s: %s" % (type(e).__name__, e), "err")
                result = "Failed — see the log."
            self._finish(result)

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
