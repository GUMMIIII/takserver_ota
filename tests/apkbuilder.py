"""Writes small APKs for the tests: binary AndroidManifest.xml and resources.arsc, as the
Android build tools produce them. Only what TAKOTA reads is modelled."""
import struct
import zipfile

ANDROID = {"label": 0x01010001, "icon": 0x01010002, "name": 0x01010003, "value": 0x01010024,
           "versionCode": 0x0101021B, "versionName": 0x0101021C, "minSdkVersion": 0x0101020C,
           "drawable": 0x01010199, "roundIcon": 0x0101052C, "src": 0x01010119,
           # vector drawings and their colours
           "width": 0x01010159, "height": 0x01010155, "viewportWidth": 0x01010402, "viewportHeight": 0x01010403,
           "alpha": 0x0101031F, "tint": 0x01010121, "pathData": 0x01010405, "fillColor": 0x01010404,
           "strokeColor": 0x01010406, "strokeWidth": 0x01010407, "strokeLineCap": 0x0101040B,
           "strokeAlpha": 0x010104CB, "fillAlpha": 0x010104CC, "fillType": 0x0101051E,
           "rotation": 0x01010326, "pivotX": 0x010101B5, "pivotY": 0x010101B6, "scaleX": 0x01010324,
           "scaleY": 0x01010325, "translateX": 0x0101045A, "translateY": 0x0101045B,
           "color": 0x010101A5, "offset": 0x01010514, "startColor": 0x0101019D, "centerColor": 0x0101020B,
           "endColor": 0x0101019E, "type": 0x010101A1, "centerX": 0x010101A2, "centerY": 0x010101A3,
           "gradientRadius": 0x010101A4, "startX": 0x01010510, "startY": 0x01010511, "endX": 0x01010512,
           "endY": 0x01010513}
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 24
WEBP = b"RIFF\x10\0\0\0WEBPVP8 " + b"\0" * 8


class Ref(int):
    """A reference to a resource (@0x7f…)."""


class Color(int):
    """A colour, 0xAARRGGBB."""


class Float(float):
    """A number with a fraction (android:viewportWidth="24.0")."""


class Dim(int):
    """A dimension in dp (android:width="24dp")."""


def _typed(value):
    """(type, data) of a value that is neither text nor a plain integer, else None."""
    if isinstance(value, Ref):
        return 0x01, int(value)
    if isinstance(value, Color):
        return 0x1C, int(value)
    if isinstance(value, Dim):
        return 0x05, (int(value) << 8) | 1
    if isinstance(value, Float):
        return 0x04, struct.unpack("<I", struct.pack("<f", value))[0]
    return None


def _len8(n):
    return bytes([n]) if n < 0x80 else bytes([0x80 | (n >> 8), n & 0xFF])


def pool(strings, utf8=False):
    offsets, blob = [], b""
    for s in strings:
        offsets.append(len(blob))
        if utf8:
            raw = s.encode("utf-8")
            blob += _len8(len(s)) + _len8(len(raw)) + raw + b"\0"
        else:
            raw = s.encode("utf-16-le")
            blob += struct.pack("<H", len(raw) // 2) + raw + b"\0\0"
    blob += b"\0" * (-len(blob) % 4)
    start = 28 + 4 * len(strings)
    return struct.pack("<HHIIIIII", 1, 28, start + len(blob), len(strings), 0, 0x100 if utf8 else 0, start, 0) + \
        struct.pack("<%dI" % len(strings), *offsets) + blob


def xml(root, utf8=False, strip_names=False):
    """root = (tag, {attribute: value}, [children]). Attributes named in ANDROID get their
    resource id; a value is a str, an int, a bool, a Ref, a Color, a Float or a Dim. strip_names
    empties the attribute names in the string pool, as resource shrinkers do."""
    attrs, strings = [], []

    def walk(node):
        for a in node[1]:
            if a in ANDROID and a not in attrs:
                attrs.append(a)
        for child in node[2]:
            walk(child)

    walk(root)
    strings = list(attrs)

    def sid(s):
        if s not in strings[len(attrs):]:
            strings.append(s)
        return len(attrs) + strings[len(attrs):].index(s)

    body = b""

    def emit(node):
        nonlocal body
        tag, values, children = node
        rows = b""
        for key, value in values.items():
            name = attrs.index(key) if key in ANDROID else sid(key)
            if _typed(value):
                rows += struct.pack("<IIIHBBI", 0xFFFFFFFF, name, 0xFFFFFFFF, 8, 0, *_typed(value))
            elif isinstance(value, bool):
                rows += struct.pack("<IIIHBBI", 0xFFFFFFFF, name, 0xFFFFFFFF, 8, 0, 0x12, 0xFFFFFFFF if value else 0)
            elif isinstance(value, int):
                rows += struct.pack("<IIIHBBI", 0xFFFFFFFF, name, 0xFFFFFFFF, 8, 0, 0x10, value)
            else:
                i = sid(value)
                rows += struct.pack("<IIIHBBI", 0xFFFFFFFF, name, i, 8, 0, 0x03, i)
        t = sid(tag)
        body += struct.pack("<HHIII", 0x0102, 16, 36 + len(rows), 1, 0xFFFFFFFF) + \
            struct.pack("<IIHHHHHH", 0xFFFFFFFF, t, 20, 20, len(values), 0, 0, 0) + rows
        for child in children:
            emit(child)
        body += struct.pack("<HHIIIII", 0x0103, 16, 24, 1, 0xFFFFFFFF, 0xFFFFFFFF, t)

    emit(root)
    names = ["" if strip_names else a for a in attrs] + strings[len(attrs):]
    resmap = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(attrs)) + struct.pack("<%dI" % len(attrs), *[ANDROID[a] for a in attrs])
    inner = pool(names, utf8) + resmap + body
    return struct.pack("<HHI", 0x0003, 8, 8 + len(inner)) + inner


def config(density=0, lang=""):
    lang = lang.encode("ascii").ljust(2, b"\0")
    return struct.pack("<IHH2s2sBBH", 64, 0, 0, lang, b"\0\0", 0, 0, density) + b"\0" * 48


def arsc(resources, utf8=True, layout="plain"):
    """resources = {resource id: [(config(…), value)]}; value is a str (string or file path),
    a Ref, a Color, a Float or a Dim. layout: plain, sparse or offset16 (the three ways a type chunk lists its entries)."""
    strings = []

    def sid(s):
        if s not in strings:
            strings.append(s)
        return strings.index(s)

    types = {}
    for resid, values in resources.items():
        for cfg, value in values:
            types.setdefault((resid >> 16) & 0xFF, {}).setdefault(cfg, {})[resid & 0xFFFF] = value
    chunks = b""
    for tid in sorted(types):
        count = max(max(e) for e in types[tid].values()) + 1
        chunks += struct.pack("<HHIBBHI", 0x0202, 16, 16 + 4 * count, tid, 0, 0, count) + b"\0" * (4 * count)
        for cfg, entries in types[tid].items():
            data, offsets = b"", {}
            for index in sorted(entries):
                offsets[index] = len(data)
                value = entries[index]
                if _typed(value):
                    data += struct.pack("<HHIHBBI", 8, 0, 0, 8, 0, *_typed(value))
                else:
                    data += struct.pack("<HHIHBBI", 8, 0, 0, 8, 0, 0x03, sid(value))
            if layout == "sparse":
                table = b"".join(struct.pack("<HH", i, offsets[i] // 4) for i in sorted(offsets))
                flags, n = 0x01, len(offsets)
            elif layout == "offset16":
                table = b"".join(struct.pack("<H", offsets[i] // 4 if i in offsets else 0xFFFF) for i in range(count))
                table += b"\0" * (-len(table) % 4)
                flags, n = 0x02, count
            else:
                table = b"".join(struct.pack("<I", offsets.get(i, 0xFFFFFFFF)) for i in range(count))
                flags, n = 0, count
            head = 20 + len(cfg)
            chunks += struct.pack("<HHIBBHII", 0x0201, head, head + len(table) + len(data), tid, flags, 0, n,
                                  head + len(table)) + cfg + table + data
    type_pool, key_pool = pool(["t%d" % i for i in range(1, max(types) + 1)]), pool(["key"])
    package = struct.pack("<I", 0x7F) + "app".encode("utf-16-le").ljust(256, b"\0") + \
        struct.pack("<IIIII", 288, 0, 288 + len(type_pool), 0, 0)
    package = struct.pack("<HHI", 0x0200, 288, 288 + len(type_pool) + len(key_pool) + len(chunks)) + package + \
        type_pool + key_pool + chunks
    inner = pool(strings, utf8) + package
    return struct.pack("<HHII", 0x0002, 12, 12 + len(inner), 1) + inner


def plugin(package="com.example.plugin", label="Example", version="1.0 (abc)", code=7, api="com.atakmap.app@5.9.0.CIV",
           description="Does things", min_sdk=24, component=True):
    """Manifest of a typical ATAK plugin; label, description and icon come from the resources."""
    meta = []
    if api is not None:
        meta.append(("meta-data", {"name": "plugin-api", "value": api}, []))
    if description is not None:
        meta.append(("meta-data", {"name": "app_desc", "value": Ref(0x7F020001)}, []))
    activity = [("activity", {"name": ".PluginActivity"}, [("intent-filter", {}, [
        ("action", {"name": "com.atakmap.app.component"}, [])])])] if component else []
    manifest = ("manifest", {"package": package, "versionCode": code, "versionName": version}, [
        ("uses-sdk", {"minSdkVersion": min_sdk}, []),
        ("application", {"label": Ref(0x7F020000), "icon": Ref(0x7F010000)}, meta + activity)])
    resources = {0x7F010000: [(config(160), "res/drawable-mdpi/ic.png"), (config(320), "res/drawable-xhdpi/ic.png"),
                              (config(640), "res/drawable-xxxhdpi/ic.png")],
                 0x7F020000: [(config(), label), (config(lang="de"), label + " (de)")],
                 0x7F020001: [(config(), description or "")]}
    files = {"res/drawable-mdpi/ic.png": PNG + b"mdpi", "res/drawable-xhdpi/ic.png": PNG + b"xhdpi",
             "res/drawable-xxxhdpi/ic.png": PNG + b"xxxhdpi"}
    return manifest, resources, files


def write(path, manifest, resources, files=None, **kw):
    """Write the APK. kw: utf8, strip_names (manifest), layout (resources)."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("AndroidManifest.xml", xml(manifest, kw.get("utf8", False), kw.get("strip_names", False)))
        if resources is not None:
            z.writestr("resources.arsc", arsc(resources, kw.get("utf8", True), kw.get("layout", "plain")))
        for name, data in (files or {}).items():
            z.writestr(name, data)
        z.writestr("classes.dex", b"dex\n035\0" + b"\0" * 64)
    return path
