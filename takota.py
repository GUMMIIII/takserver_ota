#!/usr/bin/env python3
"""TAKOTA – build an ATAK update repository (product.inf + product.infz) from plugin APKs.

Needs nothing but Python 3.8+: the APKs are read directly (binary AndroidManifest.xml and
resources.arsc), no Android SDK and no aapt.

    python3 takota.py build --out /opt/tak/webcontent/update ATAK-CIV_5.9.0_loadout.zip
    python3 takota.py build /folder/with/apks            # writes into that folder
    python3 takota.py list plugins.zip                   # only show what is inside
    python3 takota.py remove --out /opt/tak/webcontent/update com.example.plugin   # take one off again

Sources can be APK files, folders and zip archives (also zips inside zips), in any mix.
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import zipfile
import zlib

__version__ = "0.3.0"

HEADER = ("#platform (Android Windows or iOS), type (app or plugin), full package name, display/label, "
          "version, revision code (integer), relative path to APK file, relative path to icon file, "
          "description, apk hash, os requirement, tak prereq (e.g. plugin-api), apk size")

# Limits: an archive from the internet is unpacked here, possibly as root on a server.
MAX_APKS = 500
MAX_APK_BYTES = 1024 ** 3              # one APK
MAX_TOTAL_BYTES = 8 * 1024 ** 3        # everything unpacked from archives
MAX_ZIP_DEPTH = 3
MAX_PART_BYTES = 256 * 1024 ** 2       # manifest, resource table or icon inside an APK
MAX_DRAWING_BYTES = 512 * 1024        # an icon that is a drawing (XML) and has to be rendered
MAX_EDGES = 400000                     # … and the lines one of its paths may consist of
MAX_PICTURE_SIDE = 1024                # … and the width and height of a picture among its layers

# Resource ids of the android: attributes used here. Build tools may strip the attribute
# names from the manifest; the ids always stay.
A_LABEL, A_ICON, A_NAME, A_VALUE = 0x01010001, 0x01010002, 0x01010003, 0x01010024
A_VERSION_CODE, A_VERSION_NAME, A_MIN_SDK = 0x0101021B, 0x0101021C, 0x0101020C
A_DRAWABLE, A_ROUND_ICON, A_SRC = 0x01010199, 0x0101052C, 0x01010119
# … and of the attributes of vector drawings and their colours
A_WIDTH, A_HEIGHT, A_VIEWPORT_W, A_VIEWPORT_H, A_ALPHA, A_TINT = 0x01010159, 0x01010155, 0x01010402, 0x01010403, 0x0101031F, 0x01010121
A_PATH, A_FILL, A_STROKE, A_STROKE_WIDTH, A_LINE_CAP = 0x01010405, 0x01010404, 0x01010406, 0x01010407, 0x0101040B
A_STROKE_ALPHA, A_FILL_ALPHA, A_FILL_TYPE = 0x010104CB, 0x010104CC, 0x0101051E
A_ROTATION, A_PIVOT_X, A_PIVOT_Y, A_SCALE_X, A_SCALE_Y = 0x01010326, 0x010101B5, 0x010101B6, 0x01010324, 0x01010325
A_TRANSLATE_X, A_TRANSLATE_Y = 0x0101045A, 0x0101045B
A_COLOR, A_OFFSET, A_START_COLOR, A_CENTER_COLOR, A_END_COLOR = 0x010101A5, 0x01010514, 0x0101019D, 0x0101020B, 0x0101019E
A_TYPE, A_CENTER_X, A_CENTER_Y, A_RADIUS = 0x010101A1, 0x010101A2, 0x010101A3, 0x010101A4
A_START_X, A_START_Y, A_END_X, A_END_Y = 0x01010510, 0x01010511, 0x01010512, 0x01010513
ATTR_NAMES = {"label": A_LABEL, "icon": A_ICON, "name": A_NAME, "value": A_VALUE, "versionCode": A_VERSION_CODE,
              "versionName": A_VERSION_NAME, "minSdkVersion": A_MIN_SDK, "drawable": A_DRAWABLE,
              "roundIcon": A_ROUND_ICON}

T_REFERENCE, T_STRING, T_DYN_REFERENCE, T_INT_DEC, T_INT_HEX, T_BOOL = 0x01, 0x03, 0x07, 0x10, 0x11, 0x12
# @android:color/… as vector drawings use them: darker_gray, white, black, transparent, background_dark, background_light
ANDROID_COLORS = {0x01060000: 0xFFAAAAAA, 0x0106000B: 0xFFFFFFFF, 0x0106000C: 0xFF000000, 0x0106000D: 0x00000000,
                  0x0106000E: 0xFF000000, 0x0106000F: 0xFFFFFFFF}
ICON_DENSITY = 320                      # preferred density of the icon taken from the APK
ICON_PIXELS = 192                       # width and height of an icon that is rendered here
_NUMBER = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


class ApkError(Exception):
    """This file is not an APK that can be offered (broken, or not an Android app)."""


# ──────────────────────────────────────────────────────────────────────────────
#  Android binary formats
# ──────────────────────────────────────────────────────────────────────────────

def _chunk(data, pos):
    """(type, header size, size) of the chunk at pos; ApkError if it does not fit."""
    if pos + 8 > len(data):
        raise ApkError("truncated")
    kind, head, size = struct.unpack_from("<HHI", data, pos)
    if head < 8 or size < head or pos + size > len(data):
        raise ApkError("damaged chunk")
    return kind, head, size


class StringPool:
    def __init__(self, data, pos):
        kind, head, size = _chunk(data, pos)
        if kind != 0x0001 or head < 28:
            raise ApkError("string pool expected")
        self.data, self.end = data, pos + size
        self.count, _styles, flags, start, _ = struct.unpack_from("<IIIII", data, pos + 8)
        self.utf8 = bool(flags & 0x100)
        self.offsets = pos + head
        self.strings = pos + start
        if self.offsets + 4 * self.count > self.end:
            raise ApkError("damaged string pool")

    def __getitem__(self, index):
        if not 0 <= index < self.count:
            return ""
        data = self.data
        pos = self.strings + struct.unpack_from("<I", data, self.offsets + 4 * index)[0]
        try:
            if self.utf8:
                for _ in range(2):                     # length in characters, then in bytes
                    n = data[pos]
                    pos += 1
                    if n & 0x80:
                        n = ((n & 0x7F) << 8) | data[pos]
                        pos += 1
                if pos + n > self.end:
                    return ""
                return data[pos:pos + n].decode("utf-8", "replace")
            n = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, pos)[0]
                pos += 2
            if pos + 2 * n > self.end:
                return ""
            return data[pos:pos + 2 * n].decode("utf-16-le", "replace")
        except (IndexError, struct.error):
            return ""


def parse_xml(data):
    """Binary XML → list of (depth, tag, attributes). attributes: {android id or name: (type, data, text)}."""
    kind, head, size = _chunk(data, 0)
    if kind != 0x0003:
        raise ApkError("not a binary XML file")
    pool, ids, out, depth = None, [], [], 0
    pos, end = head, size
    while pos + 8 <= end:
        kind, head, size = _chunk(data, pos)
        if kind == 0x0001 and pool is None:
            pool = StringPool(data, pos)
        elif kind == 0x0180:
            ids = struct.unpack_from("<%dI" % ((size - head) // 4), data, pos + head)
        elif kind == 0x0102:
            if pool is None or head < 16 or size < head + 20:
                raise ApkError("damaged XML element")
            body = pos + head
            _ns, name, start, asize, count = struct.unpack_from("<IIHHH", data, body)
            if asize < 20 or body + start + count * asize > pos + size:
                raise ApkError("damaged XML attributes")
            attrs = {}
            for i in range(count):
                _ans, aname, raw, _vs, _r, vtype, value = struct.unpack_from("<IIIHBBI", data, body + start + i * asize)
                key = ids[aname] if aname < len(ids) and ids[aname] else ATTR_NAMES.get(pool[aname], pool[aname])
                attrs[key] = (vtype, value, pool[raw] if raw != 0xFFFFFFFF else None)
            out.append((depth, pool[name], attrs))
            depth += 1
        elif kind == 0x0103:
            depth -= 1
        pos += size
    return out


class Resources:
    """resources.arsc, read only as far as single values are looked up."""

    def __init__(self, data):
        self.data = data
        self.types = {}                 # (package id, type id) → [(config, chunk position, header size, flags, entries, start)]
        kind, head, size = _chunk(data, 0)
        if kind != 0x0002:
            raise ApkError("not a resource table")
        self.pool = None
        pos, end = head, size
        while pos + 8 <= end:
            kind, head, size = _chunk(data, pos)
            if kind == 0x0001 and self.pool is None:
                self.pool = StringPool(data, pos)
            elif kind == 0x0200 and head >= 12:
                self._package(pos, head, size)
            pos += size
        if self.pool is None:
            raise ApkError("resource table without strings")

    def _package(self, start, head, size):
        data = self.data
        package = struct.unpack_from("<I", data, start + 8)[0]
        pos, end = start + head, start + size
        while pos + 8 <= end:
            kind, chead, csize = _chunk(data, pos)
            if kind == 0x0201 and chead >= 24:
                tid, flags, _r, count, estart, csz = struct.unpack_from("<BBHIII", data, pos + 8)
                config = data[pos + 20:pos + 20 + min(csz, chead - 20)]
                self.types.setdefault((package, tid), []).append((config, pos, chead, flags, count, estart, pos + csize))
            pos += csize

    def _entry(self, t, index):
        """(value type, value) of one entry in one configuration, or None."""
        data = self.data
        _config, pos, head, flags, count, estart, end = t
        try:
            if flags & 0x01:                             # sparse: (index, offset/4) pairs
                off = None
                for i in range(count):
                    idx, o = struct.unpack_from("<HH", data, pos + head + 4 * i)
                    if idx == index:
                        off = o * 4
                        break
                if off is None:
                    return None
            elif index >= count:
                return None
            elif flags & 0x02:                           # 16-bit offsets
                off = struct.unpack_from("<H", data, pos + head + 2 * index)[0]
                if off == 0xFFFF:
                    return None
                off *= 4
            else:
                off = struct.unpack_from("<I", data, pos + head + 4 * index)[0]
                if off == 0xFFFFFFFF:
                    return None
            e = pos + estart + off
            if e + 8 > end:
                return None
            esize, eflags = struct.unpack_from("<HH", data, e)
            if eflags & 0x0008:                          # compact entry
                return eflags >> 8, struct.unpack_from("<I", data, e + 4)[0]
            if eflags & 0x0001 or e + esize + 8 > end:   # bag (style, array …): no single value
                return None
            _vs, _r, vtype, value = struct.unpack_from("<HBBI", data, e + esize)
            return vtype, value
        except struct.error:
            return None

    def values(self, resid, depth=0):
        """[(config, value type, value)] over all configurations; references are followed."""
        out = []
        for t in self.types.get((resid >> 24, (resid >> 16) & 0xFF), ()):
            found = self._entry(t, resid & 0xFFFF)
            if found is None:
                continue
            if found[0] in (T_REFERENCE, T_DYN_REFERENCE):
                if depth < 8 and found[1] and found[1] != resid:
                    out.extend((t[0], vt, v) for _c, vt, v in self.values(found[1], depth + 1))
            else:
                out.append((t[0], found[0], found[1]))
        return out

    def text(self, resid):
        """The string behind a resource id in the default language ('' if there is none)."""
        found = [(c, v) for c, vt, v in self.values(resid) if vt == T_STRING]
        if not found:
            return ""
        default = [v for c, v in found if c[8:12] in (b"", b"\0\0\0\0")]
        return self.pool[(default or [v for _c, v in found])[0]]

    def files(self, resid):
        """[(density, path inside the APK)] for a drawable or mipmap."""
        out = []
        for c, vt, v in self.values(resid):
            if vt == T_STRING:
                density = struct.unpack_from("<H", c, 14)[0] if len(c) >= 16 else 0
                out.append((density, self.pool[v]))
        return out


# ──────────────────────────────────────────────────────────────────────────────
#  One APK
# ──────────────────────────────────────────────────────────────────────────────

def _read(z, name):
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART_BYTES:
        raise ApkError("%s is too large" % name)
    return z.read(info)


def _image(data):
    """'png', 'webp' or 'jpg' if the bytes are such a picture, else None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    return None


def _field(text):
    """One field of product.inf: a single line without commas (ATAK splits the line at every comma)."""
    return re.sub(r"\s+", " ", (text or "").replace(",", " ")).strip()


# ──────────────────────────────────────────────────────────────────────────────
#  Icons that are drawings
# ──────────────────────────────────────────────────────────────────────────────
# Many apps ship their icon only as a vector drawing (XML), alone or as the foreground of an
# adaptive icon. product.inf wants a picture, so such a drawing is rendered here: paths with
# curves and arcs, fills (also gradients), strokes, groups and clip paths.

def _number(attr, default=0.0, res=None):
    """A number attribute of binary XML (float, dimension, integer or text); with res also one
    that names a resource."""
    if not attr:
        return default
    vtype, value, raw = attr
    if vtype in (T_REFERENCE, T_DYN_REFERENCE) and res:
        for _config, vt, v in res.values(value):
            if vt in (0x04, 0x05, 0x06, T_INT_DEC, T_INT_HEX):
                return _number((vt, v, None), default)
        return default
    if vtype == 0x04:
        return struct.unpack("<f", struct.pack("<I", value))[0]
    if vtype in (0x05, 0x06):                            # dimension or fraction: 24 bit mantissa, 2 bit radix
        mantissa = (value >> 8) - (0x1000000 if value & 0x80000000 else 0)
        return mantissa * (1.0, 1 / 128.0, 1 / 32768.0, 1 / 8388608.0)[(value >> 4) & 3]
    if vtype in (T_INT_DEC, T_INT_HEX):
        return float(value - 0x100000000 if value & 0x80000000 else value)
    if vtype == T_STRING:
        try:
            return float(raw)
        except (TypeError, ValueError):
            return default
    return default


def _rgba(argb):
    return ((argb >> 16 & 255) / 255.0, (argb >> 8 & 255) / 255.0, (argb & 255) / 255.0, (argb >> 24 & 255) / 255.0)


def _mul(m, n):
    """Matrix for „first n, then m“. A matrix (a, b, c, d, e, f) maps x → a·x + c·y + e, y → b·x + d·y + f."""
    return (m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1], m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
            m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5])


def _arc(x0, y0, rx, ry, turn, large, sweep, x, y):
    """An elliptical arc of path data as cubic curves [(x1, y1, x2, y2, x, y)]."""
    rx, ry = abs(rx), abs(ry)
    if not rx or not ry:
        return [(x0, y0, x, y, x, y)]                    # no radius: a straight line
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    dx, dy = (x0 - x) / 2.0, (y0 - y) / 2.0
    u, v = c * dx + s * dy, -s * dx + c * dy
    grow = u * u / (rx * rx) + v * v / (ry * ry)
    if grow > 1:                                         # radii too small to reach: scaled up
        rx, ry = rx * math.sqrt(grow), ry * math.sqrt(grow)
    below = rx * rx * v * v + ry * ry * u * u
    k = math.sqrt(max(0.0, rx * rx * ry * ry - below) / below) if below else 0.0
    if bool(large) == bool(sweep):
        k = -k
    cu, cv = k * rx * v / ry, -k * ry * u / rx
    cx, cy = c * cu - s * cv + (x0 + x) / 2.0, s * cu + c * cv + (y0 + y) / 2.0
    start = math.atan2((v - cv) / ry, (u - cu) / rx)
    span = math.atan2((-v - cv) / ry, (-u - cu) / rx) - start
    if sweep and span < 0:
        span += 2 * math.pi
    elif not sweep and span > 0:
        span -= 2 * math.pi
    parts = max(1, int(math.ceil(abs(span) / (math.pi / 2) - 1e-9)))
    step = span / parts
    h = 4.0 / 3.0 * math.tan(step / 4.0)

    def at(p, q):
        return cx + c * rx * p - s * ry * q, cy + s * rx * p + c * ry * q

    out = []
    for i in range(parts):
        a, b = start + i * step, start + (i + 1) * step
        ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
        out.append(at(ca - h * sa, sa + h * ca) + at(cb + h * sb, sb - h * cb) + ((x, y) if i == parts - 1 else at(cb, sb)))
    return out


def _commands(text):
    """Path data (the notation of SVG) as absolute commands:
    [("M", x, y) | ("L", x, y) | ("C", x1, y1, x2, y2, x, y) | ("Z",)]. ValueError if unreadable."""
    out, pos, end = [], 0, len(text)
    x = y = sx = sy = 0.0
    cmd, bend = "", None                                 # bend: the last control point, for S and T

    def num(flag=False):
        nonlocal pos
        while pos < end and text[pos] in " ,\t\r\n":
            pos += 1
        if flag and pos < end and text[pos] in "01":     # the flags of an arc may stand without a separator
            pos += 1
            return text[pos - 1] == "1"
        m = _NUMBER.match(text, pos)
        if not m:
            raise ValueError("path data")
        pos = m.end()
        return float(m.group())

    while True:
        while pos < end and text[pos] in " ,\t\r\n":
            pos += 1
        if pos >= end:
            return out
        if text[pos].isalpha():
            cmd = text[pos]
            pos += 1
            if cmd in "Zz":
                out.append(("Z",))
                x, y, bend = sx, sy, None
                continue
        elif cmd in ("", "Z", "z"):
            raise ValueError("path data")
        k, rel = cmd.upper(), cmd.islower()
        ox, oy = (x, y) if rel else (0.0, 0.0)
        if not out and k != "M":
            raise ValueError("path data")
        if k == "M":
            x, y = num() + ox, num() + oy
            sx, sy, bend = x, y, None
            out.append(("M", x, y))
            cmd = "l" if rel else "L"                    # further number pairs are lines
        elif k in ("L", "H", "V"):
            if k != "V":
                x = num() + ox
            if k != "H":
                y = num() + oy
            bend = None
            out.append(("L", x, y))
        elif k in ("C", "S"):
            if k == "C":
                x1, y1 = num() + ox, num() + oy
            else:
                x1, y1 = (2 * x - bend[1], 2 * y - bend[2]) if bend and bend[0] == "C" else (x, y)
            x2, y2 = num() + ox, num() + oy
            x, y = num() + ox, num() + oy
            bend = ("C", x2, y2)
            out.append(("C", x1, y1, x2, y2, x, y))
        elif k in ("Q", "T"):
            if k == "Q":
                qx, qy = num() + ox, num() + oy
            else:
                qx, qy = (2 * x - bend[1], 2 * y - bend[2]) if bend and bend[0] == "Q" else (x, y)
            px, py = x, y
            x, y = num() + ox, num() + oy
            bend = ("Q", qx, qy)
            out.append(("C", px + (qx - px) * 2 / 3.0, py + (qy - py) * 2 / 3.0,
                        x + (qx - x) * 2 / 3.0, y + (qy - y) * 2 / 3.0, x, y))
        elif k == "A":
            rx, ry, turn, large, sweep = num(), num(), num(), num(True), num(True)
            px, py = x, y
            x, y = num() + ox, num() + oy
            bend = None
            out.extend(("C",) + curve for curve in _arc(px, py, rx, ry, turn, large, sweep, x, y))
        else:
            raise ValueError("path data")


def _outline(commands, m):
    """A path in pixels: [(closed, [(x, y), …])], curves as short lines."""
    a, b, c, d, e, f = m
    subs, pts = [], []
    for cmd in commands:
        if cmd[0] == "Z":
            if len(pts) > 1:
                subs.append((True, pts))
            pts = pts[:1]                                # what follows without M starts where this began
            continue
        xy = [(a * cmd[i] + c * cmd[i + 1] + e, b * cmd[i] + d * cmd[i + 1] + f) for i in range(1, len(cmd), 2)]
        if cmd[0] == "M":
            if len(pts) > 1:
                subs.append((False, pts))
            pts = xy
        elif cmd[0] == "L":
            pts.append(xy[0])
        else:
            (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pts[-1], xy[0], xy[1], xy[2]
            length = math.hypot(x1 - x0, y1 - y0) + math.hypot(x2 - x1, y2 - y1) + math.hypot(x3 - x2, y3 - y2)
            n = int(min(48, max(2, length / 2.5)))
            for i in range(1, n + 1):
                t = i / float(n)
                u = 1 - t
                pts.append((u * u * u * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t * t * t * x3,
                            u * u * u * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y3))
    if len(pts) > 1:
        subs.append((False, pts))
    return subs


def _stroke(subs, half, round_ends):
    """Lines of the given half width as polygons that all turn the same way (to be filled
    without the even-odd rule): a rectangle for each piece, a disc for each corner."""
    disc = [(math.cos(i * math.pi / 4) * half, -math.sin(i * math.pi / 4) * half) for i in range(8)]
    out = []
    for closed, pts in subs:
        for (x0, y0), (x1, y1) in list(zip(pts, pts[1:])) + ([(pts[-1], pts[0])] if closed else []):
            dx, dy = x1 - x0, y1 - y0
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            nx, ny = -dy / length * half, dx / length * half
            out.append([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)])
        for x, y in (pts if closed or round_ends else pts[1:-1]):
            out.append([(x + dx, y + dy) for dx, dy in disc])
    return out


def _coverage(polygons, width, height, even_odd=False):
    """How much of each pixel the polygons cover (0…1, row by row)."""
    edges = []
    for pts in polygons:
        for i in range(len(pts)):
            (x0, y0), (x1, y1) = pts[i - 1], pts[i]      # the last point connects to the first
            if y0 == y1:
                continue
            turn = 1
            if y0 > y1:
                x0, y0, x1, y1, turn = x1, y1, x0, y0, -1
            if y1 > 0 and y0 < height:
                edges.append((y0, y1, x0, (x1 - x0) / (y1 - y0), turn))
    if len(edges) > MAX_EDGES:
        raise ValueError("drawing too large")
    edges.sort()
    cover = [0.0] * (width * height)
    active, nxt, lines = [], 0, 4                        # 4 scan lines per pixel row, exact along the row
    for py in range(height):
        part, step, hit = [0.0] * (width + 1), [0.0] * (width + 2), False
        for line in range(lines):
            y = py + (line + 0.5) / lines
            while nxt < len(edges) and edges[nxt][0] <= y:
                active.append(edges[nxt])
                nxt += 1
            if not active:
                continue
            active = [e for e in active if e[1] > y]
            cuts = sorted((e[2] + (y - e[0]) * e[3], e[4]) for e in active)
            inside = 0
            for i in range(len(cuts) - 1):
                inside = inside ^ 1 if even_odd else inside + cuts[i][1]
                if not inside:
                    continue
                xa, xb = max(cuts[i][0], 0.0), min(cuts[i + 1][0], float(width))
                if xb <= xa:
                    continue
                hit = True
                ia, ib = int(xa), int(xb)
                if ia == ib:
                    part[ia] += xb - xa
                else:
                    part[ia] += ia + 1 - xa
                    part[ib] += xb - ib
                    step[ia + 1] += 1.0
                    step[ib] -= 1.0
        if hit:
            run, base = 0.0, py * width
            for x in range(width):
                run += step[x]
                share = (part[x] + run) / lines
                if share > 0:
                    cover[base + x] = share if share < 1.0 else 1.0
    return cover


def _blend(canvas, width, cover, paint, opacity, clip):
    """Put a paint – (r, g, b, a) or a function of the pixel – onto the canvas where cover says so.
    The canvas holds r, g, b, a per pixel, colours already multiplied by a."""
    plain = None if callable(paint) else paint
    for i, share in enumerate(cover):
        if share <= 0:
            continue
        if clip is not None:
            share *= clip[i]
        r, g, b, a = plain or paint(i % width + 0.5, i // width + 0.5)
        a *= share * opacity
        if a <= 0:
            continue
        j, rest = 4 * i, 1.0 - a
        canvas[j] = r * a + canvas[j] * rest
        canvas[j + 1] = g * a + canvas[j + 1] * rest
        canvas[j + 2] = b * a + canvas[j + 2] * rest
        canvas[j + 3] = a + canvas[j + 3] * rest


def _gradient(z, res, nodes, matrix, depth):
    """A <gradient> as a function pixel → (r, g, b, a); the gradient is given in the coordinates of its path."""
    root = nodes[0][2]
    stops = []
    for d, tag, attrs in nodes[1:]:
        colour = _paint(z, res, attrs.get(A_COLOR), None, depth + 1) if d == 1 and tag == "item" else None
        if isinstance(colour, tuple):
            stops.append((_number(attrs.get(A_OFFSET)), colour))
    if not stops:
        for offset, key in ((0.0, A_START_COLOR), (0.5, A_CENTER_COLOR), (1.0, A_END_COLOR)):
            colour = _paint(z, res, root.get(key), None, depth + 1)
            if isinstance(colour, tuple):
                stops.append((offset, colour))
    if not stops:
        return None
    stops.sort(key=lambda s: s[0])
    if len(stops) == 1 or matrix is None:
        return stops[-1][1]
    a, b, c, d, e, f = matrix
    det = a * d - b * c
    if not det:
        return stops[-1][1]
    kind = int(_number(root.get(A_TYPE)))
    x0, y0 = _number(root.get(A_START_X)), _number(root.get(A_START_Y))
    dx, dy = _number(root.get(A_END_X)) - x0, _number(root.get(A_END_Y)) - y0
    cx, cy, radius = _number(root.get(A_CENTER_X)), _number(root.get(A_CENTER_Y)), _number(root.get(A_RADIUS))
    if (kind == 0 and not dx * dx + dy * dy) or (kind == 1 and radius <= 0):
        return stops[-1][1]

    def paint(px, py):
        x, y = (d * (px - e) - c * (py - f)) / det, (a * (py - f) - b * (px - e)) / det
        if kind == 0:
            t = ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)
        elif kind == 1:
            t = math.hypot(x - cx, y - cy) / radius
        else:
            t = math.atan2(y - cy, x - cx) / (2 * math.pi) % 1.0
        if t <= stops[0][0]:
            return stops[0][1]
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t <= t1:
                k = (t - t0) / (t1 - t0) if t1 > t0 else 1.0
                return tuple(p + (q - p) * k for p, q in zip(c0, c1))
        return stops[-1][1]

    return paint


def _paint(z, res, attr, matrix, depth=0):
    """What a colour attribute of a drawing stands for: (r, g, b, a), a function of the pixel
    (gradient), or None for nothing."""
    if not attr or depth > 4:
        return None
    vtype, value = attr[0], attr[1]
    if 0x1C <= vtype <= 0x1F:
        return _rgba(value)
    if vtype == 0x02:                                    # a colour of the theme, unknown here: neutral grey
        return (0.5, 0.5, 0.5, 1.0)
    if vtype not in (T_REFERENCE, T_DYN_REFERENCE) or not res or not value:
        return None
    if value >> 24 == 0x01:                              # a colour of Android itself, not part of the APK
        return _rgba(ANDROID_COLORS[value]) if value in ANDROID_COLORS else (0.5, 0.5, 0.5, 1.0)
    for _config, vt, v in res.values(value):
        if 0x1C <= vt <= 0x1F:
            return _rgba(v)
        if vt != T_STRING:
            continue
        data = _read(z, res.pool[v])                     # a colour that is a file: gradient or colour list
        if not data or data[:2] != b"\x03\x00" or len(data) > MAX_DRAWING_BYTES:
            continue
        nodes = parse_xml(data)
        if nodes and nodes[0][1] == "gradient":
            return _gradient(z, res, nodes, matrix, depth)
        items = [attrs for d, tag, attrs in nodes if d == 1 and tag == "item" and attrs.get(A_COLOR)]
        plain = [attrs for attrs in items if set(attrs) <= {A_COLOR, A_ALPHA}]      # the one without a condition
        if items:
            return _paint(z, res, (plain or items)[-1][A_COLOR], matrix, depth + 1)
    return None


def _vector(z, res, nodes, size, zoom):
    """A <vector> drawing as size × size pixels (r, g, b, a per pixel, colours multiplied by a)."""
    root = nodes[0][2]

    def num(attrs, key, default=0.0):
        return _number(attrs.get(key), default, res)

    vw, vh = num(root, A_VIEWPORT_W), num(root, A_VIEWPORT_H)
    w, h = num(root, A_WIDTH), num(root, A_HEIGHT)
    if vw <= 0 or vh <= 0:
        vw, vh = w, h
    if w <= 0 or h <= 0:
        w, h = vw, vh
    if not (vw > 0 and vh > 0):
        raise ValueError("drawing without a size")
    fit = size * zoom / max(w, h)
    canvas = [0.0] * (4 * size * size)
    stack = [(0, (w * fit / vw, 0.0, 0.0, h * fit / vh, (size - w * fit) / 2.0, (size - h * fit) / 2.0), None)]
    for depth, tag, attrs in nodes[1:]:
        while len(stack) > 1 and stack[-1][0] >= depth:
            stack.pop()                                  # the group has ended
        matrix, clip = stack[-1][1], stack[-1][2]
        if tag == "group":
            turn = math.radians(num(attrs, A_ROTATION))
            gx, gy = num(attrs, A_SCALE_X, 1.0), num(attrs, A_SCALE_Y, 1.0)
            px, py = num(attrs, A_PIVOT_X), num(attrs, A_PIVOT_Y)
            ga, gb, gc, gd = math.cos(turn) * gx, math.sin(turn) * gx, -math.sin(turn) * gy, math.cos(turn) * gy
            local = (ga, gb, gc, gd, num(attrs, A_TRANSLATE_X) + px - ga * px - gc * py,
                     num(attrs, A_TRANSLATE_Y) + py - gb * px - gd * py)
            stack.append((depth, _mul(matrix, local), clip))
            continue
        data = attrs.get(A_PATH) if tag in ("path", "clip-path") else None
        if not data:
            continue
        text = data[2] if data[0] == T_STRING else res.text(data[1]) if data[0] in (T_REFERENCE, T_DYN_REFERENCE) else ""
        subs = _outline(_commands(text or ""), matrix)
        shapes = [pts for _closed, pts in subs if len(pts) > 2]
        if tag == "clip-path":                           # holds for what follows in this group
            cover = _coverage(shapes, size, size)
            stack[-1] = (stack[-1][0], matrix, cover if clip is None else [p * q for p, q in zip(cover, clip)])
            continue
        fill = _paint(z, res, attrs.get(A_FILL), matrix)
        if fill is not None and shapes:
            _blend(canvas, size, _coverage(shapes, size, size, num(attrs, A_FILL_TYPE) == 1), fill,
                   num(attrs, A_FILL_ALPHA, 1.0), clip)
        stroke, width = _paint(z, res, attrs.get(A_STROKE), matrix), num(attrs, A_STROKE_WIDTH)
        if stroke is not None and width >= 0:            # no width given: Android draws a line one pixel wide
            half = max(0.5, width * math.sqrt(abs(matrix[0] * matrix[3] - matrix[1] * matrix[2])) / 2.0)
            _blend(canvas, size, _coverage(_stroke(subs, half, num(attrs, A_LINE_CAP) > 0), size, size), stroke,
                   num(attrs, A_STROKE_ALPHA, 1.0), clip)
    tint, alpha = _paint(z, res, root.get(A_TINT), None), min(1.0, max(0.0, num(root, A_ALPHA, 1.0)))
    if isinstance(tint, tuple) or alpha < 1.0:
        for i in range(0, len(canvas), 4):
            a = canvas[i + 3] * alpha
            if isinstance(tint, tuple):                  # the tint replaces every colour, the shape stays
                a *= tint[3]
                canvas[i:i + 4] = [tint[0] * a, tint[1] * a, tint[2] * a, a]
            else:
                canvas[i:i + 4] = [canvas[i] * alpha, canvas[i + 1] * alpha, canvas[i + 2] * alpha, a]
    return canvas


def _png(width, height, canvas):
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for i in range(4 * y * width, 4 * (y + 1) * width, 4):
            a = canvas[i + 3]
            if a <= 0:
                rows += b"\0\0\0\0"
            else:
                rows += bytes(min(255, int(v * 255 + 0.5)) for v in (canvas[i] / a, canvas[i + 1] / a, canvas[i + 2] / a, a))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b"")


def _pixels(data):
    """A PNG picture as (width, height, bytes with r, g, b, a per pixel). ValueError for what is
    not read here: other formats, interlaced pictures, 16 bits per channel."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("no PNG")
    head, palette, clear, packed, pos = None, b"", b"", [], 8
    while pos + 8 <= len(data):
        n, tag = struct.unpack_from(">I4s", data, pos)
        body = data[pos + 8:pos + 8 + n]
        if tag == b"IHDR" and len(body) >= 13:
            head = struct.unpack(">IIBBBBB", body[:13])
        elif tag == b"PLTE":
            palette = body
        elif tag == b"tRNS":
            clear = body
        elif tag == b"IDAT":
            packed.append(body)
        pos += 12 + n
    if not head:
        raise ValueError("PNG without a header")
    w, h, bits, kind, _compression, _filter, interlaced = head
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(kind)
    if not channels or interlaced or not (bits == 8 or (bits in (1, 2, 4) and channels == 1)) or \
            not 0 < w <= MAX_PICTURE_SIDE or not 0 < h <= MAX_PICTURE_SIDE:
        raise ValueError("this kind of PNG is not read")
    stride, step = (w * channels * bits + 7) // 8, max(1, channels * bits // 8)
    unpack = zlib.decompressobj()
    raw = unpack.decompress(b"".join(packed), (stride + 1) * h)
    if len(raw) < (stride + 1) * h:
        raise ValueError("PNG cut short")
    out, before = bytearray(), bytearray(stride)
    for y in range(h):
        how, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if how == 1:                                     # each row is stored as differences: to the left …
            for i in range(step, stride):
                line[i] = (line[i] + line[i - step]) & 255
        elif how == 2:                                   # … to the row above …
            for i in range(stride):
                line[i] = (line[i] + before[i]) & 255
        elif how == 3:                                   # … to the mean of both …
            for i in range(stride):
                line[i] = (line[i] + (((line[i - step] if i >= step else 0) + before[i]) >> 1)) & 255
        elif how == 4:                                   # … or to the nearest of left, above and upper left
            for i in range(stride):
                a, b, c = (line[i - step], before[i], before[i - step]) if i >= step else (0, before[i], 0)
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif how:
            raise ValueError("damaged PNG")
        before = line
        if bits < 8:                                     # several pixels in one byte
            line = bytearray((byte >> shift) & ((1 << bits) - 1) for byte in line for shift in range(8 - bits, -1, -bits))[:w]
        row = bytearray(b"\xff" * (4 * w))
        if kind == 6:
            row = line
        elif kind == 2:
            row[0::4], row[1::4], row[2::4] = line[0::3], line[1::3], line[2::3]
        elif kind == 3:
            for n in range(3):
                row[n::4] = line.translate(bytes(palette[3 * i + n] if 3 * i + n < len(palette) else 0 for i in range(256)))
            row[3::4] = line.translate(bytes(clear[i] if i < len(clear) else 255 for i in range(256)))
        else:
            top = (1 << bits) - 1 if kind == 0 else 255
            grey = line[0::channels].translate(bytes(min(255, i * 255 // top) for i in range(256)))
            row[0::4], row[1::4], row[2::4] = grey, grey, grey
            if kind == 4:
                row[3::4] = line[1::2]
        out += row
    return w, h, bytes(out)


def _put(canvas, size, picture, zoom):
    """A picture onto the canvas, as large as fits (times zoom), centred."""
    w, h, px = picture
    scale = size * zoom / float(max(w, h))
    n = min(4, max(1, int(math.ceil(1.0 / scale))))      # points looked at per pixel and direction when shrinking
    left, top = (size - w * scale) / 2.0, (size - h * scale) / 2.0
    cols = [[int((x + (i + 0.5) / n - left) / scale) for i in range(n)] for x in range(size)]
    cols = [[u for u in us if 0 <= u < w] for us in cols]
    for y in range(size):
        rows = [v for v in (int((y + (i + 0.5) / n - top) / scale) for i in range(n)) if 0 <= v < h]
        if not rows:
            continue
        for x in range(size):
            r = g = b = a = 0
            for v in rows:
                for u in cols[x]:
                    i = 4 * (v * w + u)
                    alpha = px[i + 3]
                    r, g, b, a = r + px[i] * alpha, g + px[i + 1] * alpha, b + px[i + 2] * alpha, a + alpha
            if a:
                j, k = 4 * (y * size + x), 255.0 * n * n
                rest = 1.0 - a / k
                canvas[j:j + 4] = [r / 255.0 / k + canvas[j] * rest, g / 255.0 / k + canvas[j + 1] * rest,
                                   b / 255.0 / k + canvas[j + 2] * rest, a / k + canvas[j + 3] * rest]


def _render(z, res, parts, adaptive):
    """Colours, drawings and pictures on top of each other as a PNG picture, None if nothing is
    to be seen. Of an adaptive icon the launcher shows the middle two thirds, so that part is
    drawn. ValueError if a picture among them cannot be read."""
    size, zoom = ICON_PIXELS, 1.5 if adaptive else 1.0
    canvas = [0.0] * (4 * size * size)
    for kind, what in parts:
        if kind == "color":
            _blend(canvas, size, [1.0] * (size * size), what, 1.0, None)
        elif kind == "picture":
            _put(canvas, size, _pixels(what), zoom)
        elif kind == "vector":
            top = _vector(z, res, what, size, zoom)
            for i in range(0, len(top), 4):
                a = top[i + 3]
                if a > 0:
                    canvas[i:i + 4] = [top[i + n] + canvas[i + n] * (1.0 - a) for n in range(4)]
    if adaptive:                                         # the tile gets round corners, as on a device
        r = 0.2 * size
        tile = "M%g,0H%gA%g,%g 0 0 1 %g,%gV%gA%g,%g 0 0 1 %g,%gH%gA%g,%g 0 0 1 0,%gV%gA%g,%g 0 0 1 %g,0Z" % (
            r, size - r, r, r, size, r, size - r, r, r, size - r, size, r, r, r, size - r, r, r, r, r)
        mask = _coverage([pts for _closed, pts in _outline(_commands(tile), (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))], size, size)
        for i, share in enumerate(mask):
            if share < 1.0:
                canvas[4 * i:4 * i + 4] = [v * share for v in canvas[4 * i:4 * i + 4]]
    if not any(canvas[i] > 0.004 for i in range(3, len(canvas), 4)):
        return None
    return _png(size, size, canvas)


def _files(z, res, resid):
    """The files behind a drawable or mipmap, the best first: [(kind, bytes)] with PNG pictures
    (the one nearest to ICON_DENSITY first), then other pictures, then XML drawables."""
    rated = []
    for density, path in res.files(resid):
        d = 160 if density in (0, 0xFFFF) else density
        rated.append((abs(d - ICON_DENSITY), -d, path))
    out = []
    for _score, _d, path in sorted(rated):
        try:
            data = _read(z, path)
        except (ApkError, zipfile.BadZipFile, OSError, zlib.error):
            continue
        kind = _image(data) or ("xml" if data[:2] == b"\x03\x00" else None) if data else None
        if kind:
            out.append(({"png": 0, "xml": 2}.get(kind, 1), len(out), kind, data))
    return [(kind, data) for _rank, _n, kind, data in sorted(out)]


def _target(nodes, i):
    """The drawable an element points to: its own attribute or that of the first element inside."""
    for n, (depth, _tag, attrs) in enumerate(nodes[i:]):
        if n and depth <= nodes[i][0]:
            break
        if attrs.get(A_DRAWABLE) or attrs.get(A_SRC):
            return attrs.get(A_DRAWABLE) or attrs.get(A_SRC)
    return None


def _parts(z, res, nodes, depth):
    """What an XML drawable consists of, the lowest first:
    [("picture", bytes) | ("vector", elements) | ("color", (r, g, b, a))]."""
    root = nodes[0][1]
    if root == "vector":
        return [("vector", nodes)]
    if root in ("adaptive-icon", "layer-list"):
        out = []
        for wanted in (("background", "foreground") if root == "adaptive-icon" else ("item",)):
            for i, (d, tag, _attrs) in enumerate(nodes):
                if d == 1 and tag == wanted:
                    out += _layers(z, res, _target(nodes, i), depth + 1)
        return out
    return _layers(z, res, _target(nodes, 0), depth + 1)    # a wrapper (inset, bitmap, selector …)


def _layers(z, res, attr, depth=0):
    """The drawable an attribute names, as parts to put on top of each other (see _parts)."""
    if not attr or depth > 6:
        return []
    vtype, value = attr[0], attr[1]
    if 0x1C <= vtype <= 0x1F:
        return [("color", _rgba(value))]
    if vtype not in (T_REFERENCE, T_DYN_REFERENCE) or not value:
        return []
    for _config, vt, v in res.values(value):
        if 0x1C <= vt <= 0x1F:
            return [("color", _rgba(v))]
    for kind, data in _files(z, res, value):
        if kind != "xml":
            return [("picture", data)]
        if len(data) > MAX_DRAWING_BYTES:
            continue
        try:
            nodes = parse_xml(data)
        except ApkError:
            continue
        parts = _parts(z, res, nodes, depth) if nodes else []
        if parts:
            return parts
    return []


def _icon(z, res, resid):
    """The icon as a picture (bytes), or None. A ready picture is taken as it is. An icon that is
    put together – a drawing, an adaptive icon, layers – is rendered as the device shows it.
    Where that is not possible (a layer in a format not read here), the topmost picture of
    the foreground is taken."""
    for kind, data in _files(z, res, resid):
        if kind != "xml":
            return data
        if len(data) > MAX_DRAWING_BYTES:
            continue
        try:
            nodes = parse_xml(data)
            if not nodes:
                continue
            adaptive = nodes[0][1] == "adaptive-icon"
            if adaptive:                                 # the background alone would be a blank tile
                front, back = ([part for i, (d, tag, _a) in enumerate(nodes) if d == 1 and tag == wanted
                                for part in _layers(z, res, _target(nodes, i), 1)] for wanted in ("foreground", "background"))
                parts = back + front
            else:
                front = parts = _parts(z, res, nodes, 0)
        except (ApkError, LookupError, struct.error):
            continue
        if not front:
            continue
        try:
            picture = _render(z, res, parts, adaptive)
        except (ApkError, ValueError, ArithmeticError, LookupError, struct.error, zlib.error):
            picture = None                               # something in it this cannot draw
        pictures = [part for k, part in front if k == "picture"]
        if picture or pictures:
            return picture or pictures[-1]
    return None


def read_apk(path, want_icon=True):
    """Everything product.inf needs to know about one APK. Raises ApkError."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise ApkError("not a readable APK (%s)" % e)
    with z:
        try:
            manifest = _read(z, "AndroidManifest.xml")
            if manifest is None:
                raise ApkError("no AndroidManifest.xml inside")
            nodes = parse_xml(manifest)
            table = _read(z, "resources.arsc")
            res = Resources(table) if table else None
        except (zipfile.BadZipFile, OSError, struct.error, IndexError, zlib.error) as e:
            raise ApkError("damaged (%s)" % e)

        def text(attr):
            if not attr:
                return ""
            vtype, value, raw = attr
            if vtype == T_STRING:
                return raw or ""
            if vtype in (T_REFERENCE, T_DYN_REFERENCE):
                return res.text(value) if res else ""
            if vtype in (T_INT_DEC, T_INT_HEX):
                return str(value)
            if vtype == T_BOOL:
                return "true" if value else "false"
            return raw or ""

        info = {"package": "", "version": "", "code": 0, "min_sdk": "1", "label": "", "description": "",
                "prereq": "", "type": "app", "icon": None}
        icon = None
        for depth, tag, attrs in nodes:
            if depth == 0 and tag == "manifest":
                info["package"] = text(attrs.get("package"))
                info["version"] = text(attrs.get(A_VERSION_NAME))
                code = attrs.get(A_VERSION_CODE)
                info["code"] = code[1] if code and code[0] in (T_INT_DEC, T_INT_HEX) else 0
            elif depth == 1 and tag == "uses-sdk" and attrs.get(A_MIN_SDK):
                info["min_sdk"] = text(attrs[A_MIN_SDK]) or "1"
            elif depth == 1 and tag == "application":
                info["label"] = text(attrs.get(A_LABEL))
                icon = attrs.get(A_ICON) or attrs.get(A_ROUND_ICON)
            elif depth == 2 and tag == "meta-data":
                name = text(attrs.get(A_NAME))
                if name == "app_desc":
                    info["description"] = text(attrs.get(A_VALUE))
                elif name == "plugin-api":              # the ATAK version a plugin is built for; ATAK loads
                    info["prereq"] = text(attrs.get(A_VALUE))   # nothing as a plugin that does not name one
                    info["type"] = "plugin"
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$", info["package"]):
            raise ApkError("no usable package name in the manifest")
        if re.match(r"^com\.atakmap\.app(\.[a-z]+)?$", info["package"]):
            info["type"] = "app"                        # ATAK itself names its own API level, too
        if want_icon and res and icon and icon[0] in (T_REFERENCE, T_DYN_REFERENCE):
            try:
                info["icon"] = _icon(z, res, icon[1])
            except (ApkError, zipfile.BadZipFile, OSError, struct.error, IndexError, zlib.error):
                info["icon"] = None
    return info


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


# ──────────────────────────────────────────────────────────────────────────────
#  Collecting APKs from files, folders and archives
# ──────────────────────────────────────────────────────────────────────────────

def _junk(name):
    base = name.rsplit("/", 1)[-1]
    return name.startswith("__MACOSX/") or "/__MACOSX/" in name or base.startswith("._") or base.startswith(".")


class Collector:
    def __init__(self, workdir, log):
        self.workdir, self.log = workdir, log
        self.found = []                 # (path on disk, name shown to the user, unpacked here?)
        self.skipped = []               # (name, reason)
        self.readable = set()           # paths of the APKs that could be read
        self.unpacked = 0
        self.n = 0

    def add(self, src):
        if os.path.isdir(src):
            for root, dirs, files in os.walk(src):
                dirs.sort()
                for f in sorted(files):
                    if not _junk(f) and f.lower().endswith((".apk", ".zip")):
                        self.add(os.path.join(root, f))
        elif src.lower().endswith(".apk"):
            self._apk(src, os.path.basename(src), False)
        elif zipfile.is_zipfile(src):
            self._zip(src, os.path.basename(src), 1)
        elif os.path.isfile(src):
            self.skipped.append((os.path.basename(src), "neither an APK nor a zip archive"))
        else:
            raise ApkError("%s: no such file or folder" % src)

    def _apk(self, path, shown, unpacked):
        if len(self.found) >= MAX_APKS:
            raise ApkError("more than %d APKs" % MAX_APKS)
        self.found.append((path, shown, unpacked))

    def _unpack(self, z, info, suffix):
        if info.file_size > MAX_APK_BYTES:
            self.skipped.append((info.filename, "larger than %d MB" % (MAX_APK_BYTES // 1024 ** 2)))
            return None
        self.unpacked += info.file_size
        if self.unpacked > MAX_TOTAL_BYTES:
            raise ApkError("the archives unpack to more than %d GB" % (MAX_TOTAL_BYTES // 1024 ** 3))
        self.n += 1
        target = os.path.join(self.workdir, "%04d%s" % (self.n, suffix))     # never a name from the archive
        left = info.file_size
        with z.open(info) as src, open(target, "wb") as dst:
            while True:
                block = src.read(1024 * 1024)
                if not block:
                    break
                left -= len(block)
                if left < 0:                           # more data than the archive announced
                    raise ApkError("%s: damaged archive" % info.filename)
                dst.write(block)
        return target

    def _zip(self, path, shown, depth):
        try:
            z = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError) as e:
            self.skipped.append((shown, "not a readable zip archive (%s)" % e))
            return
        with z:
            for info in sorted(z.infolist(), key=lambda i: i.filename):
                name = info.filename
                if info.is_dir() or _junk(name):
                    continue
                low = name.lower()
                try:
                    if low.endswith(".apk"):
                        target = self._unpack(z, info, ".apk")
                        if target:
                            self._apk(target, name.rsplit("/", 1)[-1], True)
                    elif low.endswith(".zip"):
                        if depth >= MAX_ZIP_DEPTH:
                            self.skipped.append((name, "archive nested too deeply"))
                            continue
                        target = self._unpack(z, info, ".zip")
                        if target:
                            self._zip(target, name.rsplit("/", 1)[-1], depth + 1)
                            os.unlink(target)
                except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, zlib.error) as e:
                    self.skipped.append((name, "could not be unpacked (%s)" % e))


def _safe_name(name, taken):
    """File name that works unchanged in a URL; unique within the output folder."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(name)[0]).strip("._") or "plugin"
    stem, out, i = stem[:120], None, 1
    while out is None or out.lower() in taken:
        out = "%s%s.apk" % (stem, "" if i == 1 else "-%d" % i)
        i += 1
    taken.add(out.lower())
    return out


# ──────────────────────────────────────────────────────────────────────────────
#  Building the repository
# ──────────────────────────────────────────────────────────────────────────────

def _left_out(info, kept):
    """A package can be offered only once: why this file is not the one."""
    if (info["label"] or "") != (kept["label"] or ""):
        reason = "shares the package %s with %s - a package is offered once, the higher version code wins (%s, kept: %s)" % (
            info["package"], kept["label"] or kept["shown"], info["code"], kept["code"])
    else:
        reason = "older or same build of %s (%s, kept: %s)" % (info["package"], info["code"], kept["code"])
    return {"file": info["shown"], "reason": reason, "label": info["label"] or "", "version": info["version"] or "",
            "kept": kept["label"] or "", "kept_file": kept["shown"]}


def _examine(collector, log, icons=True):
    """Read every collected APK; of several files with one package name keep the highest version
    code (of equal ones the first)."""
    builds = {}
    for path, shown, unpacked in collector.found:
        try:
            info = read_apk(path, icons)
        except ApkError as e:
            collector.skipped.append((shown, str(e)))
            log("  ! %s: %s" % (shown, e))
            continue
        except Exception as e:                          # one unreadable file must not stop the whole run
            collector.skipped.append((shown, "could not be read (%s: %s)" % (type(e).__name__, e)))
            log("  ! %s: could not be read (%s)" % (shown, type(e).__name__))
            continue
        collector.readable.add(path)
        info.update(path=path, shown=shown, unpacked=unpacked)
        builds.setdefault(info["package"], []).append(info)
    products, dropped = [], []
    for group in builds.values():
        kept = max(group, key=lambda i: i["code"])
        products.append(kept)
        dropped += [_left_out(i, kept) for i in group if i is not kept]
    return sorted(products, key=lambda i: (i["label"] or i["package"]).lower()), dropped


def _write_repo(target, products, log, place):
    """product.inf, product.infz and the icons into target. place(info) puts the APK there and
    returns its file name."""
    rows, icons = [HEADER], []
    for info in products:
        name = place(info)
        path = os.path.join(target, name)
        label = _field(info["label"]) or os.path.splitext(name)[0]
        icon = ""
        if info["icon"]:
            icon = os.path.splitext(name)[0] + ".png"
            with open(os.path.join(target, icon), "wb") as f:
                f.write(info["icon"])
            os.chmod(os.path.join(target, icon), 0o644)
            icons.append(icon)
        size = os.path.getsize(path)
        info.update(file=name, icon_file=icon, size=size, sha256=sha256(path), label=label,
                    description=_field(info["description"]) or "No description for %s" % label)
        rows.append(",".join(["Android", info["type"], info["package"], label, _field(info["version"]), str(info["code"]),
                              name, icon, info["description"], info["sha256"], _field(info["min_sdk"]),
                              _field(info["prereq"]), str(size)]))
        log("  %s %s (%s)%s" % (label, info["version"], info["package"], "" if icon else " – no icon"))
    inf = os.path.join(target, "product.inf")
    with open(inf, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    infz = os.path.join(target, "product.infz")
    with zipfile.ZipFile(infz, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(inf, "product.inf")
        for icon in icons:
            z.write(os.path.join(target, icon), icon)
    for f in (inf, infz):
        os.chmod(f, 0o644)


def _summary(products, collector, dropped, out):
    return {
        "takota": __version__, "out": out,
        "products": [{k: p[k] for k in ("package", "label", "version", "code", "type", "prereq", "min_sdk", "file",
                                        "icon_file", "size", "sha256", "description")} for p in products],
        "dropped": dropped,
        "skipped": [{"file": f, "reason": r} for f, r in collector.skipped],
    }


def build(sources, out=None, keep=False, log=print):
    """Build the repository.

    out=None: sources must be one folder; the repository is written into it (APKs stay where they are).
    out=DIR:  DIR is replaced as a whole by the new repository — complete or not at all. With keep=True
              the APKs already offered in DIR stay on offer (a newer build of the same package wins).
    Returns the summary (see _summary); raises ApkError if nothing can be offered."""
    sources = [os.path.abspath(s) for s in sources]
    if out is None:
        if len(sources) != 1 or not os.path.isdir(sources[0]):
            raise ApkError("without --out, exactly one folder with APKs is expected")
        return _build_in_place(sources[0], log)
    out = os.path.abspath(out)
    parent = os.path.dirname(out)
    if not os.path.isdir(parent):
        raise ApkError("%s: no such folder" % parent)
    for s in sources:
        if s == out or s.startswith(out + os.sep) or out.startswith(s + os.sep):
            raise ApkError("source and --out must not contain each other: %s" % s)
    work = tempfile.mkdtemp(prefix=".takota-", dir=parent)       # same file system as out: the swap is a rename
    try:
        collector = Collector(os.path.join(work, "in"), log)
        os.mkdir(collector.workdir)
        if keep and os.path.isdir(out):
            for f in sorted(os.listdir(out)):
                if f.lower().endswith(".apk"):
                    collector._apk(os.path.join(out, f), f, False)
        offered = {path for path, _shown, _unpacked in collector.found}
        for s in sources:
            collector.add(s)
        log("%d APK(s) found" % (len(collector.found) - len(offered)))
        products, dropped = _examine(collector, log)
        if not collector.readable - offered:             # also with --keep: the sources must bring something
            raise ApkError("no usable APK found")
        stage = os.path.join(work, "out")
        os.mkdir(stage)

        taken = set()

        def place(info):
            name = _safe_name(info["shown"], taken)
            target = os.path.join(stage, name)
            if info["unpacked"]:
                os.replace(info["path"], target)
            else:
                shutil.copyfile(info["path"], target)
            os.chmod(target, 0o644)
            return name

        _write_repo(stage, products, log, place)
        os.chmod(stage, 0o755)
        old = os.path.join(work, "old")
        if os.path.lexists(out):
            os.replace(out, old)
        try:
            os.replace(stage, out)
        except OSError:
            if os.path.lexists(old):
                os.replace(old, out)
            raise
        return _summary(products, collector, dropped, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def remove(out, packages, log=print):
    """Take the given packages off the repository in out; the other APKs stay as they are and
    product.inf / product.infz are written anew. out is replaced as a whole (complete or not at all);
    with nothing left it is removed. Returns the summary (see _summary; "out" is None when nothing is
    left); raises ApkError if a package is not offered there."""
    out = os.path.abspath(out)
    want = set(packages)
    if not want:
        raise ApkError("which packages?")
    if not os.path.isdir(out):
        raise ApkError("%s: nothing is offered there" % out)
    collector = Collector(None, log)
    for f in sorted(os.listdir(out)):
        if f.lower().endswith(".apk") and not _junk(f):
            collector._apk(os.path.join(out, f), f, False)
    products, dropped = _examine(collector, log)
    missing = sorted(want - {p["package"] for p in products})
    if missing:
        raise ApkError("not offered: %s" % ", ".join(missing))
    keep = [p for p in products if p["package"] not in want]
    work = tempfile.mkdtemp(prefix=".takota-", dir=os.path.dirname(out))     # same file system: the swap is a rename
    try:
        stage = os.path.join(work, "out")
        os.mkdir(stage)

        def place(info):
            name = os.path.basename(info["path"])
            target = os.path.join(stage, name)
            try:
                os.link(info["path"], target)          # no second copy of large APKs on the disk
            except OSError:
                shutil.copyfile(info["path"], target)
            os.chmod(target, 0o644)
            return name

        if keep:
            _write_repo(stage, keep, log, place)
        for p in products:
            if p["package"] in want:
                log("  removed: %s %s (%s)" % (_field(p["label"]) or p["shown"], _field(p["version"]), p["package"]))
        os.chmod(stage, 0o755)
        old = os.path.join(work, "old")
        os.replace(out, old)
        if keep:
            try:
                os.replace(stage, out)
            except OSError:
                os.replace(old, out)
                raise
        return _summary(keep, collector, dropped, out if keep else None)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _build_in_place(folder, log):
    collector = Collector(None, log)
    for f in sorted(os.listdir(folder)):
        if f.lower().endswith(".apk") and not _junk(f):
            collector._apk(os.path.join(folder, f), f, False)
    log("%d APK(s) found" % len(collector.found))
    products, dropped = _examine(collector, log)
    if not products:
        raise ApkError("no usable APK found in %s" % folder)
    taken = {f.lower() for f in os.listdir(folder) if f.lower().endswith(".apk")}

    def place(info):
        have = os.path.basename(info["path"])
        if re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", have):
            return have
        name = _safe_name(have, taken)                   # a name with blanks or umlauts does not work in a URL
        os.replace(info["path"], os.path.join(folder, name))
        log("  renamed: %s → %s" % (have, name))
        return name

    _write_repo(folder, products, log, place)
    return _summary(products, collector, dropped, folder)


# ──────────────────────────────────────────────────────────────────────────────
#  Command line
# ──────────────────────────────────────────────────────────────────────────────

def _table(products):
    rows = [("Name", "Version", "Type", "For", "Package")] + \
           [(p["label"], p["version"], p["type"], p["prereq"] or "–", p["package"]) for p in products]
    width = [max(len(r[i]) for r in rows) for i in range(5)]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, width)).rstrip() for r in rows)


def main(argv=None):
    p = argparse.ArgumentParser(prog="takota", description="Build an ATAK update repository (product.inf, product.infz) from plugin APKs.")
    p.add_argument("--version", action="version", version="takota " + __version__)
    sub = p.add_subparsers(dest="cmd")
    b = sub.add_parser("build", help="write the repository")
    b.add_argument("sources", nargs="+", metavar="SOURCE", help="APK file, folder or zip archive")
    b.add_argument("--out", metavar="DIR", help="folder the server offers (e.g. /opt/tak/webcontent/update); it is replaced as a whole")
    b.add_argument("--keep", action="store_true", help="with --out: keep what DIR already offers and add to it")
    b.add_argument("--summary", metavar="FILE", help="write what was done as JSON to FILE ('-' = standard output)")
    b.add_argument("--quiet", action="store_true")
    rm = sub.add_parser("remove", help="take packages off the repository in --out, keep the rest")
    rm.add_argument("packages", nargs="+", metavar="PACKAGE", help="package name, e.g. com.atakmap.android.example.plugin")
    rm.add_argument("--out", metavar="DIR", required=True, help="folder the server offers")
    rm.add_argument("--summary", metavar="FILE", help="write what is left as JSON to FILE ('-' = standard output)")
    rm.add_argument("--quiet", action="store_true")
    ls = sub.add_parser("list", help="show what the sources contain, write nothing")
    ls.add_argument("sources", nargs="+", metavar="SOURCE")
    ls.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 2
    try:
        if a.cmd == "list":
            with tempfile.TemporaryDirectory(prefix="takota-") as work:
                collector = Collector(work, lambda _m: None)
                for s in a.sources:
                    collector.add(os.path.abspath(s))
                products, dropped = _examine(collector, lambda _m: None, icons=False)
                for q in products:
                    q.update(file=q["shown"], icon_file="", size=os.path.getsize(q["path"]), sha256="",
                             label=_field(q["label"]) or q["shown"], description=_field(q["description"]))
                summary = _summary(products, collector, dropped, None)
            if a.json:
                print(json.dumps(summary, indent=2, ensure_ascii=False))
            else:
                print(_table(summary["products"]) if products else "No usable APK found.")
                for kind in ("dropped", "skipped"):
                    for e in summary[kind]:
                        print("%s: %s – %s" % (kind, e["file"], e["reason"]))
            return 0 if products else 1
        quiet = a.quiet or a.summary == "-"
        log = (lambda _m: None) if quiet else (lambda m: print(m, flush=True))
        if a.cmd == "remove":
            summary = remove(a.out, a.packages, log)
        else:
            summary = build(a.sources, a.out, a.keep, log)
        if a.summary == "-":
            print(json.dumps(summary, indent=2, ensure_ascii=False))
        elif a.summary:
            with open(a.summary, "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2, ensure_ascii=False)
        if not quiet:
            for kind in ("dropped", "skipped"):
                for e in summary[kind]:
                    print("%s: %s – %s" % (kind, e["file"], e["reason"]))
            print("Done: %d product(s) in %s" % (len(summary["products"]), summary["out"] or "– nothing left, folder removed"))
        return 0
    except ApkError as e:
        print("takota: %s" % e, file=sys.stderr)
        return 1
    except OSError as e:
        print("takota: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
