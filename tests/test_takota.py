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
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import apkbuilder as ab      # noqa: E402
import takota                # noqa: E402
from apkbuilder import Color, Dim, Float, Ref   # noqa: E402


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
        # a foreground that cannot be drawn: no icon, not the bare background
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


def png(width, height, pixels, kind=6, how=0, bits=8, extra=b""):
    """A PNG file. pixels: per pixel the samples of its kind – (r, g, b, a), (r, g, b), (grey, a),
    (grey,) or (palette index,); how: the row filter (0…4) used for every row; extra: chunks
    before the picture data (palette, transparency)."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[kind]
    step, packed, before = max(1, channels * bits // 8), b"", None
    for y in range(height):
        samples = [v for p in pixels[y * width:(y + 1) * width] for v in p]
        if bits < 8:                                     # several pixels in one byte
            samples += [0] * (-len(samples) % (8 // bits))
            samples = [sum(v << (8 - bits - bits * i) for i, v in enumerate(samples[n:n + 8 // bits]))
                       for n in range(0, len(samples), 8 // bits)]
        before = before or [0] * len(samples)
        line = []
        for i, v in enumerate(samples):
            a, b, c = (samples[i - step], before[i], before[i - step]) if i >= step else (0, before[i], 0)
            near = min((abs(b - c), 0, a), (abs(a - c), 1, b), (abs(a + b - 2 * c), 2, c))[2]
            line.append((v - (0, a, b, (a + b) // 2, near)[how]) & 255)
        packed += bytes([how] + line)
        before = samples
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, bits, kind, 0, 0, 0)) + extra + \
        chunk(b"IDAT", zlib.compress(packed)) + chunk(b"IEND", b"")


def shown(picture):
    """(width, height, function x, y → (r, g, b, a)) of a PNG as takota writes it."""
    assert picture[:8] == b"\x89PNG\r\n\x1a\n", picture[:8]
    chunks, pos = {}, 8
    while pos < len(picture):
        n, tag = struct.unpack_from(">I4s", picture, pos)
        body = picture[pos + 8:pos + 8 + n]
        assert struct.unpack_from(">I", picture, pos + 8 + n)[0] == zlib.crc32(tag + body) & 0xFFFFFFFF, tag
        chunks[tag] = chunks.get(tag, b"") + body
        pos += 12 + n
    width, height, bits, kind = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
    assert (bits, kind) == (8, 6), (bits, kind)
    raw = zlib.decompress(chunks[b"IDAT"])
    assert len(raw) == height * (4 * width + 1) and not any(raw[y * (4 * width + 1)] for y in range(height))
    return width, height, lambda x, y: tuple(raw[y * (4 * width + 1) + 1 + 4 * x:y * (4 * width + 1) + 5 + 4 * x])


def vector(*children, **attrs):
    """A drawing of 24 × 24 units (8 pixels each in the rendered icon)."""
    size = attrs.pop("size", 24)
    return ("vector", dict({"width": Dim(size), "height": Dim(size), "viewportWidth": Float(size),
                            "viewportHeight": Float(size)}, **attrs), list(children))


def shape(data, **attrs):
    return ("path", dict({"pathData": data}, **attrs), [])


RED, BLUE, WHITE, NOTHING = (255, 0, 0, 255), (0, 0, 255, 255), (255, 255, 255, 255), (0, 0, 0, 0)
LEFT_HALF, ALL = "M0,0h12v24h-12z", "M0,0h24v24h-24z"


class Icons(Base):
    """Icons that are not a ready picture: drawings, adaptive icons, layers."""

    def icon(self, root, resources=None, files=None):
        manifest, res, content = ab.plugin()
        res[0x7F010000] = [(ab.config(0xFFFE), "res/drawable/ic.xml")]
        res.update(resources or {})
        content["res/drawable/ic.xml"] = ab.xml(root)
        content.update(files or {})
        return takota.read_apk(ab.write(self.path("icon.apk"), manifest, res, content))["icon"]

    def at(self, root, *points, **kw):
        width, height, pixel = shown(self.icon(root, **kw))
        self.assertEqual((width, height), (192, 192))
        return [pixel(x, y) for x, y in points]

    def test_icon_that_is_a_drawing_becomes_a_picture(self):
        self.assertEqual(self.at(vector(shape(LEFT_HALF, fillColor=Color(0xFFFF0000))), (40, 100), (95, 100), (96, 100), (150, 100)),
                         [RED, RED, NOTHING, NOTHING])

    def test_path_data_in_all_its_spellings(self):
        self.assertEqual(takota._commands("M1 2 3 4h1v1H0V0z"), [("M", 1, 2), ("L", 3, 4), ("L", 4, 4), ("L", 4, 5), ("L", 0, 5),
                                                                  ("L", 0, 0), ("Z",)])
        self.assertEqual(takota._commands("m1.5.5-3e1,2"), [("M", 1.5, 0.5), ("L", -28.5, 2.5)])
        self.assertEqual(takota._commands("M0,0C0,10 10,10 10,0S20,-10 20,0")[2], ("C", 10, -10, 20, -10, 20, 0))
        self.assertEqual(takota._commands("M0,0Q3,0 3,3T6,6"), [("M", 0, 0), ("C", 2, 0, 3, 1, 3, 3), ("C", 3, 5, 4, 6, 6, 6)])
        self.assertEqual(takota._commands("M2,12a10,10 0 1020,0"), takota._commands("M 2 12 a 10 10 0 1 0 20 0"))
        for broken in ("L1,2", "M1,2X", "M1", "M1,2z3"):
            with self.assertRaises(ValueError):
                takota._commands(broken)

    def test_arcs_make_a_circle(self):
        width, height, pixel = shown(self.icon(vector(shape("M2,12a10,10 0 1 0 20,0a10,10 0 1 0 -20,0z", fillColor=Color(0xFF000000)))))
        area = sum(pixel(x, y)[3] for y in range(height) for x in range(width)) / 255.0
        self.assertAlmostEqual(area / (3.14159265 * 80 * 80), 1.0, delta=0.01)
        self.assertEqual([pixel(96, 96)[3], pixel(96, 20)[3], pixel(8, 8)[3], pixel(184, 184)[3]], [255, 255, 0, 0])

    def test_fill_rule(self):
        ring = "M2,2h20v20h-20zM8,8h8v8h-8z"
        self.assertEqual(self.at(vector(shape(ring, fillColor=Color(0xFFFF0000))), (30, 96), (96, 96)), [RED, RED])
        self.assertEqual(self.at(vector(shape(ring, fillColor=Color(0xFFFF0000), fillType=1)), (30, 96), (96, 96)), [RED, NOTHING])

    def test_lines(self):
        line = self.at(vector(shape("M4,12h16", strokeColor=Color(0xFF0000FF), strokeWidth=Float(2))),
                       (96, 96), (96, 90), (96, 101), (96, 84), (96, 108), (28, 96), (164, 96))
        self.assertEqual(line, [BLUE, BLUE, BLUE, NOTHING, NOTHING, NOTHING, NOTHING])
        # no width given: Android draws such a line one pixel wide
        hair = self.at(vector(shape("M4,12h16", strokeColor=Color(0xFF0000FF))), (96, 95), (96, 96), (96, 92), (96, 99))
        self.assertEqual([p[3] > 100 for p in hair], [True, True, False, False])
        # fill and line of one path: the line lies on top
        both = self.at(vector(shape("M6,6h12v12h-12z", fillColor=Color(0xFFFF0000), strokeColor=Color(0xFF0000FF),
                                    strokeWidth=Float(2))), (96, 96), (48, 96))
        self.assertEqual(both, [RED, BLUE])

    def test_groups_move_turn_and_clip(self):
        red = shape(LEFT_HALF, fillColor=Color(0xFFFF0000))
        self.assertEqual(self.at(vector(("group", {"translateX": Float(12)}, [red])), (40, 100), (150, 100)), [NOTHING, RED])
        turned = ("group", {"rotation": Float(90), "pivotX": Float(12), "pivotY": Float(12)}, [red])
        self.assertEqual(self.at(vector(turned), (100, 40), (100, 150)), [RED, NOTHING])
        half = ("group", {"scaleX": Float(0.5), "scaleY": Float(0.5)}, [red])
        self.assertEqual(self.at(vector(half, red), (150, 100)), [NOTHING])
        self.assertEqual(self.at(vector(half), (40, 40), (40, 100), (60, 40)), [RED, NOTHING, NOTHING])
        clipped = ("group", {}, [("clip-path", {"pathData": "M0,0h24v12h-24z"}, []), shape(ALL, fillColor=Color(0xFFFF0000))])
        after = shape("M0,20h24v4h-24z", fillColor=Color(0xFF0000FF))       # outside the group nothing is clipped
        self.assertEqual(self.at(vector(clipped, after), (96, 40), (96, 150), (96, 180)), [RED, NOTHING, BLUE])

    def test_colours_and_sizes_from_resources(self):
        resources = {0x7F030000: [(ab.config(), Color(0xFF00FF00))], 0x7F030001: [(ab.config(), "res/color/list.xml")],
                     0x7F040000: [(ab.config(), Dim(24))]}
        files = {"res/color/list.xml": ab.xml(("selector", {}, [("item", {"color": Color(0xFF0000FF), "state_pressed": True}, []),
                                                                ("item", {"color": Ref(0x7F030000)}, [])]))}
        root = vector(shape(LEFT_HALF, fillColor=Ref(0x7F030000)), shape("M12,0h12v12h-12z", fillColor=Ref(0x0106000B)),
                      shape("M12,12h12v12h-12z", fillColor=Ref(0x7F030001)), width=Ref(0x7F040000), height=Ref(0x7F040000))
        self.assertEqual(self.at(root, (40, 100), (150, 40), (150, 150), resources=resources, files=files),
                         [(0, 255, 0, 255), WHITE, (0, 255, 0, 255)])

    def test_gradient(self):
        resources = {0x7F030001: [(ab.config(), "res/color/g.xml")]}
        files = {"res/color/g.xml": ab.xml(("gradient", {"startX": Float(0), "startY": Float(0), "endX": Float(24), "endY": Float(0), "type": 0}, [
            ("item", {"offset": Float(0), "color": Color(0xFFFF0000)}, []), ("item", {"offset": Float(1), "color": Color(0xFF0000FF)}, [])]))}
        left, middle, right = self.at(vector(shape(ALL, fillColor=Ref(0x7F030001))), (1, 96), (96, 96), (190, 96),
                                      resources=resources, files=files)
        self.assertTrue(left[0] > 245 and left[2] < 10 and right[2] > 245 and right[0] < 10, (left, right))
        self.assertTrue(abs(middle[0] - 127) < 4 and abs(middle[2] - 128) < 4 and middle[3] == 255, middle)

    def test_tint_and_transparency(self):
        root = vector(shape(LEFT_HALF, fillColor=Color(0xFFFF0000), fillAlpha=Float(0.5)), tint=Color(0xFF0000FF))
        (pixel,) = self.at(root, (40, 100))
        self.assertEqual(pixel[:3], (0, 0, 255))
        self.assertTrue(abs(pixel[3] - 128) <= 1, pixel)

    def test_adaptive_icon_of_colour_and_drawing_becomes_a_tile(self):
        root = ("adaptive-icon", {}, [("foreground", {"drawable": Ref(0x7F010001)}, []), ("background", {"drawable": Ref(0x7F030000)}, [])])
        resources = {0x7F010001: [(ab.config(), "res/drawable/fg.xml")], 0x7F030000: [(ab.config(), Color(0xFF336699))]}
        files = {"res/drawable/fg.xml": ab.xml(vector(shape("M36,36h36v36h-36z", fillColor=Color(0xFFFFFFFF)), size=108))}
        # the device shows the middle two thirds of both layers, with round corners
        self.assertEqual(self.at(root, (96, 96), (60, 96), (40, 96), (96, 4), (1, 1), (190, 190), resources=resources, files=files),
                         [WHITE, WHITE, (0x33, 0x66, 0x99, 255), (0x33, 0x66, 0x99, 255), NOTHING, NOTHING])

    def test_layers_of_colour_and_picture_are_merged(self):
        root = ("layer-list", {}, [("item", {"drawable": Ref(0x7F030000)}, []), ("item", {}, [("bitmap", {"src": Ref(0x7F010001)}, [])])])
        resources = {0x7F010001: [(ab.config(480), "res/drawable/top.png")], 0x7F030000: [(ab.config(), Color(0xFF262626))]}
        files = {"res/drawable/top.png": png(2, 2, [RED, NOTHING, NOTHING, BLUE], how=4)}
        self.assertEqual(self.at(root, (48, 48), (144, 48), (48, 144), (144, 144), resources=resources, files=files),
                         [RED, (0x26, 0x26, 0x26, 255), (0x26, 0x26, 0x26, 255), BLUE])
        # a picture this cannot read (here: no real PNG) is taken as it is rather than left out
        files["res/drawable/top.png"] = ab.PNG + b"top"
        self.assertEqual(self.icon(root, resources=resources, files=files), ab.PNG + b"top")
        resources[0x7F010001] = [(ab.config(480), "res/drawable/top.webp")]
        files["res/drawable/top.webp"] = ab.WEBP
        self.assertEqual(self.icon(root, resources=resources, files=files), ab.WEBP)

    def test_png_pictures_of_every_kind_are_read(self):
        many = [((i * 37 + 11) % 256, (i * 91 + 5) % 256, (i * i * 53) % 256, (i * 29 + 200) % 256) for i in range(63)]
        for how in range(5):                             # every way a row can be stored
            self.assertEqual(takota._pixels(png(9, 7, many, how=how)), (9, 7, bytes(v for p in many for v in p)), how)
            self.assertEqual(takota._pixels(png(9, 7, [p[:3] for p in many], kind=2, how=how)),
                             (9, 7, bytes(v for p in many for v in p[:3] + (255,))), how)
        pixels = [(10, 20, 30, 255), (200, 100, 50, 128), (0, 0, 0, 0), (255, 255, 255, 255), (1, 2, 3, 4), (250, 5, 130, 77)]
        self.assertEqual(takota._pixels(png(3, 2, [(p[0], p[3]) for p in pixels], kind=4, how=3)),
                         (3, 2, bytes(v for p in pixels for v in (p[0], p[0], p[0], p[3]))))
        self.assertEqual(takota._pixels(png(3, 2, [(p[0],) for p in pixels], kind=0, how=1)),
                         (3, 2, bytes(v for p in pixels for v in (p[0], p[0], p[0], 255))))
        self.assertEqual(takota._pixels(png(3, 2, [(1,), (0,), (1,), (1,), (1,), (0,)], kind=0, bits=1))[2],
                         bytes(v for bit in (1, 0, 1, 1, 1, 0) for v in (255 * bit, 255 * bit, 255 * bit, 255)))
        palette = struct.pack(">I4s", 9, b"PLTE") + bytes([255, 0, 0, 0, 255, 0, 0, 0, 255]) + b"\0\0\0\0" + \
            struct.pack(">I4s", 2, b"tRNS") + bytes([255, 64]) + b"\0\0\0\0"
        self.assertEqual(takota._pixels(png(3, 2, [(0,), (1,), (2,), (2,), (1,), (0,)], kind=3, bits=2, extra=palette))[2],
                         bytes(RED + (0, 255, 0, 64) + BLUE + BLUE + (0, 255, 0, 64) + RED))
        interlaced = bytearray(png(3, 2, pixels))
        interlaced[28] = 1
        for unread in (bytes(interlaced), png(1, 1, [(0, 0, 0, 0, 0, 0, 0, 0)], bits=16), ab.PNG, ab.WEBP, b""):
            with self.assertRaises(ValueError):
                takota._pixels(unread)

    def test_drawing_that_cannot_be_read_or_shows_nothing_is_no_icon(self):
        self.assertIsNone(self.icon(vector(shape("M0,0 this is no path", fillColor=Color(0xFFFF0000)))))
        self.assertIsNone(self.icon(vector(shape(ALL))))                    # no colour: nothing to see
        self.assertIsNone(self.icon(("vector", {}, [shape(ALL, fillColor=Color(0xFFFF0000))])))     # no size
        self.assertIsNone(self.icon(("shape", {}, [])))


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


class Remove(Base):
    def test_taking_one_package_off_keeps_the_rest(self):
        self.build([self.apk("a.apk", package="com.example.a"), self.apk("b.apk", package="com.example.b"),
                    self.apk("c.apk", package="com.example.c")])
        with open(self.path("update", "b.apk"), "rb") as f:
            b = f.read()
        summary = takota.remove(self.path("update"), ["com.example.a", "com.example.c"], log=self.log.append)
        self.assertEqual([p["package"] for p in summary["products"]], ["com.example.b"])
        self.assertEqual(sorted(os.listdir(self.path("update"))), ["b.apk", "b.png", "product.inf", "product.infz"])
        self.assertEqual([r[2] for r in self.rows()], ["com.example.b"])
        with zipfile.ZipFile(self.path("update", "product.infz")) as z:
            self.assertEqual(sorted(z.namelist()), ["b.png", "product.inf"])
            self.assertNotIn(b"com.example.a", z.read("product.inf"))
        with open(self.path("update", "b.apk"), "rb") as f:
            self.assertEqual(f.read(), b)                       # the APK that stays is untouched
        self.assertTrue(any(line.startswith("  removed: ") and "com.example.a" in line for line in self.log))

    def test_unknown_package_changes_nothing(self):
        self.build([self.apk("a.apk", package="com.example.a")])
        before = sorted(os.listdir(self.path("update")))
        with self.assertRaisesRegex(takota.ApkError, "not offered: com.example.x"):
            takota.remove(self.path("update"), ["com.example.a", "com.example.x"], log=self.log.append)
        self.assertEqual(sorted(os.listdir(self.path("update"))), before)
        with self.assertRaises(takota.ApkError):
            takota.remove(self.path("update"), [], log=self.log.append)
        with self.assertRaises(takota.ApkError):
            takota.remove(self.path("nothing"), ["com.example.a"], log=self.log.append)

    def test_removing_the_last_removes_the_folder(self):
        self.build([self.apk("a.apk", package="com.example.a")])
        summary = takota.remove(self.path("update"), ["com.example.a"], log=self.log.append)
        self.assertEqual((summary["products"], summary["out"]), ([], None))
        self.assertFalse(os.path.exists(self.path("update")))
        self.assertEqual(os.listdir(self.dir), ["a.apk"])        # no work folder left behind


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

    def test_remove(self):
        self.run_cli("build", "--out", self.path("update"), self.apk("a.apk", package="com.example.a"),
                     self.apk("b.apk", package="com.example.b"))
        code, out, _ = self.run_cli("remove", "--out", self.path("update"), "--summary", "-", "com.example.a")
        self.assertEqual(code, 0)
        self.assertEqual([p["package"] for p in json.loads(out)["products"]], ["com.example.b"])
        code, out, _ = self.run_cli("remove", "--out", self.path("update"), "com.example.b")
        self.assertEqual(code, 0)
        self.assertIn("Done: 0 product(s) in – nothing left, folder removed", out)
        code, out, err = self.run_cli("remove", "--out", self.path("update"), "com.example.b")
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"^takota: .*nothing is offered there\n$")

    def test_errors_are_one_line_and_exit_1(self):
        code, out, err = self.run_cli("build", "--out", self.path("update"), self.path("missing.zip"))
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"^takota: .*no such file or folder\n$")
        self.assertEqual(self.run_cli("list", self.path("nothing"))[0], 1)


if __name__ == "__main__":
    unittest.main()
