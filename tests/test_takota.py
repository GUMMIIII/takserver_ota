"""Tests for takota.py. Run:  python3 -m unittest discover -s tests

The APKs are written by apkbuilder.py in the binary formats of the Android build tools;
no real plugin is part of this repository."""
import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import apkbuilder as ab      # noqa: E402
import takota                # noqa: E402
from apkbuilder import Ref   # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.log = []

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def apk(self, name="plugin.apk", files_extra=None, write=None, **kw):
        manifest, resources, files = ab.plugin(**kw)
        files.update(files_extra or {})
        return ab.write(self.path(name), manifest, resources, files, **(write or {}))

    def build(self, sources, out="update", **kw):
        return takota.build(sources, self.path(out) if out else None, log=self.log.append, **kw)

    def rows(self, out="update"):
        with open(self.path(out, "product.inf"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], takota.HEADER)
        return [line.split(",") for line in lines[1:]]


class ReadApk(Base):
    def test_plugin_in_all_layouts_of_the_build_tools(self):
        for write in ({}, {"utf8": True, "strip_names": True, "layout": "sparse"}, {"utf8": False, "layout": "offset16"}):
            with self.subTest(write):
                info = takota.read_apk(self.apk(write=write))
                icon = info.pop("icon")
                self.assertEqual(info, {"package": "com.example.plugin", "version": "1.0 (abc)", "code": 7, "min_sdk": "24",
                                        "label": "Example", "description": "Does things",
                                        "prereq": "com.atakmap.app@5.9.0.CIV", "type": "plugin"})
                self.assertEqual(icon, ab.PNG + b"xhdpi")       # closest to 320 dpi, not the first one listed

    def test_label_comes_from_the_default_language(self):
        manifest, resources, files = ab.plugin()
        resources[0x7F020000] = [(ab.config(lang="de"), "Beispiel"), (ab.config(), "Example")]
        self.assertEqual(takota.read_apk(ab.write(self.path("a.apk"), manifest, resources, files))["label"], "Example")

    def test_label_and_description_written_directly_into_the_manifest(self):
        manifest = ("manifest", {"package": "com.example.direct", "versionCode": 3, "versionName": "3.0"}, [
            ("application", {"label": "Direct"}, [
                ("meta-data", {"name": "app_desc", "value": "Plain text"}, []),
                ("meta-data", {"name": "plugin-api", "value": "com.atakmap.app@5.8.0.CIV"}, [])])])
        info = takota.read_apk(ab.write(self.path("a.apk"), manifest, None))
        self.assertEqual((info["label"], info["description"], info["min_sdk"], info["icon"]), ("Direct", "Plain text", "1", None))

    def test_adaptive_icon_is_followed_to_its_picture(self):
        manifest, resources, files = ab.plugin()
        resources[0x7F010000] = [(ab.config(0xFFFE), "res/mipmap-anydpi-v26/ic.xml")]
        resources[0x7F010001] = [(ab.config(480), "res/drawable-xxhdpi/fg.png")]
        files["res/mipmap-anydpi-v26/ic.xml"] = ab.xml(("adaptive-icon", {}, [
            ("background", {"drawable": Ref(0x7F030000)}, []), ("foreground", {"drawable": Ref(0x7F010001)}, [])]))
        files["res/drawable-xxhdpi/fg.png"] = ab.PNG + b"foreground"
        self.assertEqual(takota.read_apk(ab.write(self.path("a.apk"), manifest, resources, files))["icon"], ab.PNG + b"foreground")
        # a foreground that is a drawing only: no icon, not the bare background
        resources[0x7F010001] = [(ab.config(), "res/drawable/fg.xml")]
        resources[0x7F030000] = [(ab.config(480), "res/drawable-xxhdpi/bg.png")]
        files.update({"res/drawable/fg.xml": ab.xml(("vector", {}, [])), "res/drawable-xxhdpi/bg.png": ab.PNG + b"background"})
        self.assertIsNone(takota.read_apk(ab.write(self.path("b.apk"), manifest, resources, files))["icon"])

    def test_png_is_preferred_other_pictures_are_taken_if_there_is_none(self):
        manifest, resources, files = ab.plugin()
        resources[0x7F010000] = [(ab.config(320), "res/a.webp"), (ab.config(640), "res/b.png")]
        files.update({"res/a.webp": ab.WEBP, "res/b.png": ab.PNG + b"big"})
        self.assertEqual(takota.read_apk(ab.write(self.path("a.apk"), manifest, resources, files))["icon"], ab.PNG + b"big")
        resources[0x7F010000] = [(ab.config(320), "res/a.webp")]
        self.assertEqual(takota.read_apk(ab.write(self.path("b.apk"), manifest, resources, files))["icon"], ab.WEBP)

    def test_icon_that_is_missing_or_no_picture_gives_none(self):
        manifest, resources, files = ab.plugin()
        resources[0x7F010000] = [(ab.config(320), "res/gone.png"), (ab.config(160), "res/text.png")]
        files["res/text.png"] = b"not a picture"
        self.assertIsNone(takota.read_apk(ab.write(self.path("a.apk"), manifest, resources, files))["icon"])

    def test_reference_loops_end(self):
        manifest, resources, files = ab.plugin()
        resources[0x7F020000] = [(ab.config(), Ref(0x7F020002))]
        resources[0x7F020002] = [(ab.config(), Ref(0x7F020000))]
        self.assertEqual(takota.read_apk(ab.write(self.path("a.apk"), manifest, resources, files))["label"], "")

    def test_what_counts_as_a_plugin(self):
        self.assertEqual(takota.read_apk(self.apk("a.apk", api=None, component=False))["type"], "app")
        # companion apps of a plugin announce themselves to ATAK without being plugins (no API level named)
        self.assertEqual(takota.read_apk(self.apk("b.apk", api=None, component=True))["type"], "app")
        self.assertEqual(takota.read_apk(self.apk("c.apk", component=False))["type"], "plugin")
        # ATAK itself names its API level too, but is offered as an app
        for package in ("com.atakmap.app.civ", "com.atakmap.app"):
            self.assertEqual(takota.read_apk(self.apk("d.apk", package=package, component=False))["type"], "app")

    def test_files_that_are_no_apk(self):
        with open(self.path("text.apk"), "w") as f:
            f.write("hello")
        with zipfile.ZipFile(self.path("empty.apk"), "w") as z:
            z.writestr("classes.dex", b"")
        with zipfile.ZipFile(self.path("text-manifest.apk"), "w") as z:
            z.writestr("AndroidManifest.xml", "<manifest package='a.b'/>")
        with zipfile.ZipFile(self.path("cut.apk"), "w") as z:
            z.writestr("AndroidManifest.xml", ab.xml(ab.plugin()[0])[:90])
        ab.write(self.path("noname.apk"), ("manifest", {"package": "nodots"}, []), None)
        for name in ("text.apk", "empty.apk", "text-manifest.apk", "cut.apk", "noname.apk", "missing.apk"):
            with self.subTest(name), self.assertRaises(takota.ApkError):
                takota.read_apk(self.path(name))

    def test_random_bytes_never_crash_the_reader(self):
        import random
        rnd = random.Random(7)
        good_xml, good_arsc = ab.xml(ab.plugin()[0]), ab.arsc(ab.plugin()[1])
        for i in range(300):
            xml, arsc = bytearray(good_xml), bytearray(good_arsc)
            for blob in (xml, arsc):
                for _ in range(rnd.randint(1, 6)):
                    blob[rnd.randrange(len(blob))] = rnd.randrange(256)
            with zipfile.ZipFile(self.path("fuzz.apk"), "w") as z:
                z.writestr("AndroidManifest.xml", bytes(xml))
                z.writestr("resources.arsc", bytes(arsc))
            try:
                takota.read_apk(self.path("fuzz.apk"))
            except takota.ApkError:
                pass


class Build(Base):
    def test_repository_from_a_zip(self):
        a = self.apk("ATAK Plugin Größe 1.0.apk", label="Mapper, the good one", description="Line one\nline, two")
        b = self.apk("second.apk", package="com.example.second", label="Second", code=12, version="2.1")
        with zipfile.ZipFile(self.path("loadout.zip"), "w") as z:
            z.write(a, "Products/ATAK Plugin Größe 1.0.apk")
            z.write(b, "Products/second.apk")
            z.writestr("Products/readme.txt", "hello")
            z.writestr("__MACOSX/Products/._second.apk", "junk")
            z.writestr("Products/._hidden.apk", "junk")
        summary = self.build([self.path("loadout.zip")])
        rows = self.rows()
        self.assertEqual([len(r) for r in rows], [13, 13])
        self.assertEqual(rows[0][:9], ["Android", "plugin", "com.example.plugin", "Mapper the good one", "1.0 (abc)", "7",
                                       "ATAK_Plugin_Gr_e_1.0.apk", "ATAK_Plugin_Gr_e_1.0.png", "Line one line two"])
        self.assertEqual(rows[1][2:8], ["com.example.second", "Second", "2.1", "12", "second.apk", "second.png"])
        with open(a, "rb") as f:
            data = f.read()
        self.assertEqual(rows[0][9:], [hashlib.sha256(data).hexdigest(), "24", "com.atakmap.app@5.9.0.CIV", str(len(data))])
        self.assertEqual(sorted(os.listdir(self.path("update"))),
                         ["ATAK_Plugin_Gr_e_1.0.apk", "ATAK_Plugin_Gr_e_1.0.png", "product.inf", "product.infz", "second.apk", "second.png"])
        with open(self.path("update", "ATAK_Plugin_Gr_e_1.0.apk"), "rb") as f:
            self.assertEqual(f.read(), data)
        with zipfile.ZipFile(self.path("update", "product.infz")) as z:
            self.assertEqual(sorted(z.namelist()), ["ATAK_Plugin_Gr_e_1.0.png", "product.inf", "second.png"])
            with open(self.path("update", "product.inf"), "rb") as f:
                self.assertEqual(z.read("product.inf"), f.read())
            self.assertEqual(z.read("second.png"), ab.PNG + b"xhdpi")
        for name in os.listdir(self.path("update")):
            self.assertEqual(stat.S_IMODE(os.stat(self.path("update", name)).st_mode), 0o644, name)
        self.assertEqual(stat.S_IMODE(os.stat(self.path("update")).st_mode), 0o755)
        self.assertEqual([p["package"] for p in summary["products"]], ["com.example.plugin", "com.example.second"])
        self.assertEqual(summary["skipped"], [])
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith(".takota-")], [])

    def test_zip_in_zip_folders_and_single_files_together(self):
        os.mkdir(self.path("folder"))
        self.apk(os.path.join("folder", "one.apk"), package="com.example.one")
        two = self.apk("two.apk", package="com.example.two")
        three = self.apk("three.apk", package="com.example.three")
        with zipfile.ZipFile(self.path("inner.zip"), "w") as z:
            z.write(three, "deep/three.apk")
        with zipfile.ZipFile(self.path("outer.zip"), "w") as z:
            z.write(self.path("inner.zip"), "plugins/inner.zip")
        summary = self.build([self.path("folder"), two, self.path("outer.zip")])
        self.assertEqual(sorted(p["package"] for p in summary["products"]),
                         ["com.example.one", "com.example.three", "com.example.two"])

    def test_of_several_builds_the_newest_is_offered(self):
        self.apk("old.apk", code=5, version="0.5")
        self.apk("new.apk", code=9, version="0.9")
        self.apk("same.apk", code=9, version="0.9-again")
        summary = self.build([self.path("old.apk"), self.path("new.apk"), self.path("same.apk")])
        self.assertEqual([(p["file"], p["version"]) for p in summary["products"]], [("new.apk", "0.9")])
        self.assertEqual(sorted(d["file"] for d in summary["dropped"]), ["old.apk", "same.apk"])
        self.assertEqual({d["kept_file"] for d in summary["dropped"]}, {"new.apk"})
        self.assertTrue(all(d["reason"].startswith("older or same build") for d in summary["dropped"]))
        self.assertEqual(sorted(f for f in os.listdir(self.path("update")) if f.endswith(".apk")), ["new.apk"])

    def test_two_products_with_one_package_name_are_told_apart(self):
        # ATAK lists a package once; which file lost, and to what, has to be visible
        self.apk("full.apk", code=5, label="Drone Tool")
        self.apk("blue.apk", code=9, label="Drone Tool - Blue")
        summary = self.build([self.path("full.apk"), self.path("blue.apk")])
        self.assertEqual([p["label"] for p in summary["products"]], ["Drone Tool - Blue"])
        (lost,) = summary["dropped"]
        self.assertEqual((lost["file"], lost["label"], lost["kept"], lost["kept_file"]),
                         ("full.apk", "Drone Tool", "Drone Tool - Blue", "blue.apk"))
        self.assertIn("shares the package", lost["reason"])

    def test_broken_files_are_skipped_and_named(self):
        self.apk("good.apk")
        with open(self.path("broken.apk"), "w") as f:
            f.write("nothing")
        with open(self.path("notes.txt"), "w") as f:
            f.write("nothing")
        summary = self.build([self.path("good.apk"), self.path("broken.apk"), self.path("notes.txt")])
        self.assertEqual(len(summary["products"]), 1)
        self.assertEqual(sorted(s["file"] for s in summary["skipped"]), ["broken.apk", "notes.txt"])

    def test_names_in_an_archive_cannot_leave_the_output_folder(self):
        with zipfile.ZipFile(self.path("evil.zip"), "w") as z:
            z.write(self.apk("x.apk"), "../../outside.apk")
            z.write(self.apk("y.apk", package="com.example.y"), "/abs/y.apk")
        self.build([self.path("evil.zip")])
        self.assertEqual(sorted(f for f in os.listdir(self.path("update")) if f.endswith(".apk")), ["outside.apk", "y.apk"])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.dir), "outside.apk")))

    def test_same_file_name_twice_gets_two_names(self):
        with zipfile.ZipFile(self.path("two.zip"), "w") as z:
            z.write(self.apk("a.apk"), "one/Plugin.apk")
            z.write(self.apk("b.apk", package="com.example.b"), "two/plugin.apk")
        summary = self.build([self.path("two.zip")])
        self.assertEqual(sorted(p["file"] for p in summary["products"]), ["Plugin.apk", "plugin-2.apk"])

    def test_output_folder_is_replaced_as_a_whole(self):
        self.build([self.apk("first.apk", package="com.example.first")])
        with open(self.path("update", "leftover.txt"), "w") as f:
            f.write("x")
        self.build([self.apk("second.apk", package="com.example.second")])
        self.assertEqual(sorted(os.listdir(self.path("update"))), ["product.inf", "product.infz", "second.apk", "second.png"])

    def test_keep_adds_to_what_is_offered(self):
        self.build([self.apk("first.apk", package="com.example.first"), self.apk("both-1.apk", package="com.example.both", code=1)])
        summary = self.build([self.apk("second.apk", package="com.example.second"),
                              self.apk("both-2.apk", package="com.example.both", code=2)], keep=True)
        self.assertEqual(sorted(p["file"] for p in summary["products"]), ["both-2.apk", "first.apk", "second.apk"])
        self.assertEqual(sorted(r[6] for r in self.rows()), ["both-2.apk", "first.apk", "second.apk"])
        self.assertNotIn("both-1.apk", os.listdir(self.path("update")))
        # an older build than the one on offer is a usable source, even though nothing changes
        again = self.build([self.apk("both-0.apk", package="com.example.both", code=0)], keep=True)
        self.assertEqual(sorted(p["file"] for p in again["products"]), ["both-2.apk", "first.apk", "second.apk"])

    def test_keep_still_needs_a_source_that_brings_something(self):
        self.build([self.apk("first.apk")])
        with zipfile.ZipFile(self.path("empty.zip"), "w") as z:
            z.writestr("readme.txt", "no plugins here")
        with self.assertRaisesRegex(takota.ApkError, "no usable APK found"):
            self.build([self.path("empty.zip")], keep=True)
        self.assertEqual(sorted(f for f in os.listdir(self.path("update")) if f.endswith(".apk")), ["first.apk"])

    def test_nothing_usable_leaves_everything_as_it_was(self):
        self.build([self.apk("first.apk")])
        before = sorted(os.listdir(self.path("update")))
        with zipfile.ZipFile(self.path("empty.zip"), "w") as z:
            z.writestr("readme.txt", "no plugins here")
        with self.assertRaises(takota.ApkError):
            self.build([self.path("empty.zip")])
        self.assertEqual(sorted(os.listdir(self.path("update"))), before)
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith(".takota-")], [])

    def test_source_and_output_must_not_contain_each_other(self):
        os.makedirs(self.path("update", "in"))
        self.apk(os.path.join("update", "in", "a.apk"))
        for sources, out in (([self.path("update", "in")], "update"), ([self.dir], "update"), ([self.path("update")], "update")):
            with self.assertRaises(takota.ApkError):
                self.build(sources, out)
        self.assertTrue(os.path.exists(self.path("update", "in", "a.apk")))

    def test_limits(self):
        old = takota.MAX_APKS, takota.MAX_TOTAL_BYTES
        self.addCleanup(lambda: setattr(takota, "MAX_APKS", old[0]) or setattr(takota, "MAX_TOTAL_BYTES", old[1]))
        with zipfile.ZipFile(self.path("many.zip"), "w") as z:
            for i in range(3):
                z.write(self.apk("p%d.apk" % i, package="com.example.p%d" % i), "p%d.apk" % i)
        takota.MAX_APKS = 2
        with self.assertRaisesRegex(takota.ApkError, "more than 2 APKs"):
            self.build([self.path("many.zip")])
        takota.MAX_APKS, takota.MAX_TOTAL_BYTES = 500, 1000
        with self.assertRaisesRegex(takota.ApkError, "unpack to more than"):
            self.build([self.path("many.zip")])
        self.assertFalse(os.path.exists(self.path("update")))


class InPlace(Base):
    def test_folder_with_apks_becomes_the_repository(self):
        os.mkdir(self.path("apks"))
        self.apk(os.path.join("apks", "Mein Plugin.apk"))
        self.apk(os.path.join("apks", "other.apk"), package="com.example.other")
        self.apk(os.path.join("apks", "other-old.apk"), package="com.example.other", code=1)
        summary = self.build([self.path("apks")], out=None)
        self.assertEqual(sorted(os.listdir(self.path("apks"))),
                         ["Mein_Plugin.apk", "Mein_Plugin.png", "other-old.apk", "other.apk", "other.png", "product.inf", "product.infz"])
        self.assertEqual(sorted(r[6] for r in self.rows("apks")), ["Mein_Plugin.apk", "other.apk"])
        self.assertEqual([d["file"] for d in summary["dropped"]], ["other-old.apk"])
        again = self.build([self.path("apks")], out=None)          # a second run changes nothing
        self.assertEqual(sorted(p["file"] for p in again["products"]), ["Mein_Plugin.apk", "other.apk"])

    def test_renaming_never_overwrites_another_apk(self):
        os.mkdir(self.path("apks"))
        self.apk(os.path.join("apks", "a b.apk"), package="com.example.one")
        self.apk(os.path.join("apks", "a_b.apk"), package="com.example.two")
        summary = self.build([self.path("apks")], out=None)
        self.assertEqual({p["package"]: p["file"] for p in summary["products"]},
                         {"com.example.one": "a_b-2.apk", "com.example.two": "a_b.apk"})

    def test_needs_exactly_one_folder(self):
        with self.assertRaises(takota.ApkError):
            self.build([self.apk("a.apk")], out=None)


class CommandLine(Base):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = takota.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_list_shows_and_writes_nothing(self):
        apk = self.apk("a.apk")
        code, out, _ = self.run_cli("list", apk)
        self.assertEqual(code, 0)
        self.assertIn("Example  1.0 (abc)  plugin  com.atakmap.app@5.9.0.CIV  com.example.plugin", out)
        code, out, _ = self.run_cli("list", "--json", apk)
        self.assertEqual(json.loads(out)["products"][0]["package"], "com.example.plugin")
        self.assertEqual(os.listdir(self.dir), ["a.apk"])

    def test_build_with_summary(self):
        apk = self.apk("a.apk")
        code, out, _ = self.run_cli("build", "--out", self.path("update"), "--summary", self.path("s.json"), apk)
        self.assertEqual(code, 0)
        self.assertIn("Done: 1 product(s)", out)
        with open(self.path("s.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["products"][0]["file"], "a.apk")
        code, out, _ = self.run_cli("build", "--out", self.path("update"), "--summary", "-", apk)
        self.assertEqual(json.loads(out)["takota"], takota.__version__)

    def test_errors_are_one_line_and_exit_1(self):
        code, out, err = self.run_cli("build", "--out", self.path("update"), self.path("missing.zip"))
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"^takota: .*no such file or folder\n$")
        self.assertEqual(self.run_cli("list", self.path("nothing"))[0], 1)


if __name__ == "__main__":
    unittest.main()
