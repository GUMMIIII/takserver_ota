"""Tests for the window (takota_gui.py). They need tkinter and a display; without them they are skipped."""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import apkbuilder as ab      # noqa: E402
import takota                # noqa: E402

try:
    import tkinter
    import takota_gui as gui
    TK = True
except ImportError:          # no tkinter
    TK = False


@unittest.skipUnless(TK, "tkinter is missing")
class RemoveInTheWindow(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        apks = []
        for name in ("a", "b", "c"):
            manifest, resources, files = ab.plugin(package="com.example." + name, label=name.upper())
            apks.append(ab.write(os.path.join(self.dir, name + ".apk"), manifest, resources, files))
        self.out = os.path.join(self.dir, "update")
        takota.build(apks, self.out, log=lambda _m: None)

    def test_index_and_other_files(self):
        products = gui.read_index(self.out)
        self.assertEqual([(p["package"], p["label"], p["file"], p["icon"]) for p in products],
                         [("com.example.a", "A", "a.apk", "a.png"), ("com.example.b", "B", "b.apk", "b.png"),
                          ("com.example.c", "C", "c.apk", "c.png")])
        self.assertEqual(gui.other_files(self.out, products), [])
        with open(os.path.join(self.out, "notes.txt"), "w") as f:
            f.write("x")
        self.assertEqual(gui.other_files(self.out, products), ["notes.txt"])
        self.assertEqual(gui.read_index(self.dir), [])

    def run_remove(self, app, choose, confirm=True):
        """Press "Remove…" with the dialog answering by itself; wait until the work is done."""
        asked = []

        class Dialog:
            def __init__(self, parent, products):
                self.chosen = choose(products)

        old = gui.RemoveDialog, gui.messagebox.askokcancel, app.wait_window
        gui.RemoveDialog = Dialog
        gui.messagebox.askokcancel = lambda title, text, **kw: asked.append(text) or confirm
        app.wait_window = lambda _w: None
        # The work runs in a second thread that reports through after(): that needs the real main loop.
        def poll():
            if app._running:
                app.after(20, poll)
            else:
                app.quit()
        try:
            app._remove()
            if app._running:
                app.after(20, poll)
                stop = app.after(30000, app.quit)            # never hang the test run
                app.mainloop()
                app.after_cancel(stop)
            app.update()                                     # let the last log lines arrive
        finally:
            gui.RemoveDialog, gui.messagebox.askokcancel, app.wait_window = old
        return asked

    def test_remove_through_the_window(self):
        try:
            app = gui.TakotaApp()
        except tkinter.TclError as e:                        # no display
            self.skipTest("no display: %s" % e)
        self.addCleanup(app.destroy)
        app.out_var.set(self.out)
        asked = self.run_remove(app, lambda ps: [ps[0]["package"]], confirm=False)        # asked, then cancelled
        self.assertIn("• A", asked[0])
        self.assertEqual(len(gui.read_index(self.out)), 3)
        self.run_remove(app, lambda ps: [ps[0]["package"], ps[2]["package"]])
        self.assertEqual([p["package"] for p in gui.read_index(self.out)], ["com.example.b"])
        self.assertIn("Done: 1 product(s) left", app.log.get("1.0", "end"))
        self.assertEqual(str(app.remove_btn["state"]), "normal")
        asked = self.run_remove(app, lambda ps: [p["package"] for p in ps])
        self.assertIn("the folder is removed", asked[0])
        self.assertFalse(os.path.exists(self.out))
        self.assertIn("nothing left", app.log.get("1.0", "end"))


if __name__ == "__main__":
    unittest.main()
