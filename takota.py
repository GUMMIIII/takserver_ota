#!/usr/bin/env python3
"""TAKOTA – build an ATAK update repository (product.inf + product.infz) from plugin APKs.

Needs nothing but Python 3.8+: the APKs are read directly (binary AndroidManifest.xml and
resources.arsc), no Android SDK and no aapt.

    python3 takota.py build --out /opt/tak/webcontent/update ATAK-CIV_5.9.0_loadout.zip
    python3 takota.py build /folder/with/apks            # writes into that folder
    python3 takota.py list plugins.zip                   # only show what is inside

Sources can be APK files, folders and zip archives (also zips inside zips), in any mix.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import zipfile
import zlib

__version__ = "0.2.0"

HEADER = ("#platform (Android Windows or iOS), type (app or plugin), full package name, display/label, "
          "version, revision code (integer), relative path to APK file, relative path to icon file, "
          "description, apk hash, os requirement, tak prereq (e.g. plugin-api), apk size")

# Limits: an archive from the internet is unpacked here, possibly as root on a server.
MAX_APKS = 500
MAX_APK_BYTES = 1024 ** 3              # one APK
MAX_TOTAL_BYTES = 8 * 1024 ** 3        # everything unpacked from archives
MAX_ZIP_DEPTH = 3
MAX_PART_BYTES = 256 * 1024 ** 2       # manifest, resource table or icon inside an APK

# Resource ids of the android: attributes used here. Build tools may strip the attribute
# names from the manifest; the ids always stay.
A_LABEL, A_ICON, A_NAME, A_VALUE = 0x01010001, 0x01010002, 0x01010003, 0x01010024
A_VERSION_CODE, A_VERSION_NAME, A_MIN_SDK = 0x0101021B, 0x0101021C, 0x0101020C
A_DRAWABLE, A_ROUND_ICON = 0x01010199, 0x0101052C
ATTR_NAMES = {"label": A_LABEL, "icon": A_ICON, "name": A_NAME, "value": A_VALUE, "versionCode": A_VERSION_CODE,
              "versionName": A_VERSION_NAME, "minSdkVersion": A_MIN_SDK, "drawable": A_DRAWABLE,
              "roundIcon": A_ROUND_ICON}

T_REFERENCE, T_STRING, T_DYN_REFERENCE, T_INT_DEC, T_INT_HEX, T_BOOL = 0x01, 0x03, 0x07, 0x10, 0x11, 0x12
ICON_DENSITY = 320                      # preferred density of the icon taken from the APK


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


def _icon(z, res, resid, depth=0):
    """Bytes of the best picture behind an icon resource, or None. An adaptive icon (XML) is
    followed to its foreground picture."""
    files = res.files(resid)
    rated = []
    for density, path in files:
        d = 160 if density in (0, 0xFFFF) else density
        rated.append((abs(d - ICON_DENSITY), -d, path))
    others = []                                          # (0, picture that is no PNG) and (1, binary XML)
    for _score, _d, path in sorted(rated):
        try:
            data = _read(z, path)
        except (ApkError, zipfile.BadZipFile, OSError, zlib.error):
            continue
        if not data:
            continue
        if _image(data) == "png":
            return data
        if _image(data):
            others.append((0, data))                     # other picture formats: only if there is no PNG
        elif data[:2] == b"\x03\x00":
            others.append((1, data))
    for is_xml, data in sorted(others, key=lambda x: x[0]):
        if not is_xml:
            return data
        if depth >= 3:
            continue
        try:
            nodes = parse_xml(data)
        except ApkError:
            continue
        for _depth, tag, attrs in nodes:                 # the background alone would be a blank tile
            ref = attrs.get(A_DRAWABLE)
            if tag == "foreground" and ref and ref[0] in (T_REFERENCE, T_DYN_REFERENCE):
                found = _icon(z, res, ref[1], depth + 1)
                if found:
                    return found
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
            except (zipfile.BadZipFile, OSError, struct.error, IndexError, zlib.error):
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


def _examine(collector, log):
    """Read every collected APK; of several files with one package name keep the highest version
    code (of equal ones the first)."""
    builds = {}
    for path, shown, unpacked in collector.found:
        try:
            info = read_apk(path)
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
                products, dropped = _examine(collector, lambda _m: None)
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
        summary = build(a.sources, a.out, a.keep, (lambda _m: None) if quiet else (lambda m: print(m, flush=True)))
        if a.summary == "-":
            print(json.dumps(summary, indent=2, ensure_ascii=False))
        elif a.summary:
            with open(a.summary, "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2, ensure_ascii=False)
        if not quiet:
            for kind in ("dropped", "skipped"):
                for e in summary[kind]:
                    print("%s: %s – %s" % (kind, e["file"], e["reason"]))
            print("Done: %d product(s) in %s" % (len(summary["products"]), summary["out"]))
        return 0
    except ApkError as e:
        print("takota: %s" % e, file=sys.stderr)
        return 1
    except OSError as e:
        print("takota: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
