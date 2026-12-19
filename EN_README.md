# TAKOTA – ATAK update repository for your TAK Server (English)

TAKOTA turns a pile of ATAK plugin APKs into the folder a TAK Server offers to its
clients: the APKs, their icons and the index files `product.inf` and `product.infz`.
ATAK then lists the plugins under *TAK Package Management* and installs or updates them
over the air.

It needs Python 3.8 or newer and nothing else. The APKs are read directly; the Android
SDK and `aapt` are not required (they were up to version 0.1).

---

## Contents

1. [On the server: one command](#1-on-the-server-one-command)
2. [On a desktop: the window](#2-on-a-desktop-the-window)
3. [What the sources may be](#3-what-the-sources-may-be)
4. [What is written](#4-what-is-written)
5. [Getting it onto the TAK Server](#5-getting-it-onto-the-tak-server)
6. [Pointing ATAK at it](#6-pointing-atak-at-it)
7. [Troubleshooting](#7-troubleshooting)

---

## 1. On the server: one command

Copy `takota.py` (the one file is enough) and the archive with the plugins to the server.

```bash
python3 takota.py build --out /opt/tak/webcontent/update ATAK-CIV_5.9.0_loadout.zip
sudo chown -R tak:tak /opt/tak/webcontent/update
```

`--out` names the folder the server offers. It is replaced as a whole — completely or,
if something goes wrong, not at all; ATAK never sees a half-written index. To add to
what is already offered instead of replacing it:

```bash
python3 takota.py build --keep --out /opt/tak/webcontent/update new-plugin.apk
```

ATAK tells products apart by their package name, so each package is offered once: of
several files with the same package name the one with the highest version code wins.
This also holds between what is already there and what is added, and between two
variants of one product that share a package name (tak.gov ships UAS Tool in two such
variants). The run names every file it left out and what it lost to; to offer the other
one, take the unwanted file out of the source.

To take single products off again, by package name (`takota.py list` and the column
*Package* show it). The other APKs stay as they are, `product.inf` and `product.infz` are
written anew, and the folder is swapped in one step; removing the last one removes the folder:

```bash
python3 takota.py remove --out /opt/tak/webcontent/update com.example.plugin
```

To look into an archive without writing anything:

```bash
python3 takota.py list ATAK-CIV_5.9.0_loadout.zip
```

| Option | Meaning |
|--------|---------|
| `--out DIR` | folder that becomes the repository (replaced as a whole) |
| `--keep` | with `--out`: keep the APKs already offered in DIR |
| `remove PACKAGE …` | take these packages off the repository in `--out`, keep the rest |
| `--summary FILE` | write what was done as JSON (`-` = standard output, for scripts) |
| `--quiet` | print nothing but errors |

The exit status is 0 on success and 1 if nothing could be offered; the reason is one
line on standard error.

---

## 2. On a desktop: the window

**Windows** — in PowerShell, inside the repository folder:

```powershell
.\install_windows.ps1
```

**Linux**

```bash
bash setup.sh
```

**Anywhere with Python and tkinter**

```bash
python3 takota_gui.py
```

Both scripts only check for Python (and tkinter on Linux), install it if it is missing
and open the window. In the window: choose a folder with APKs or a zip archive, choose
the output folder, press **Run**. With a folder of APKs and no output folder the
repository is written into that folder. **Remove…** lists what the repository in the
output folder offers; select one or more products and they are taken off again (the
same as `takota.py remove`).

If PowerShell refuses to run the script: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

`build_exe.bat` builds a single `dist\TAKOTA.exe` with PyInstaller for machines without
Python.

---

## 3. What the sources may be

Any mix of

- single `.apk` files,
- folders (searched with their sub-folders),
- zip archives, also zip archives inside zip archives — for example the plugin
  download from [tak.gov](https://tak.gov) as it comes.

Files that are no APK are skipped and named at the end. Files macOS adds to archives
(`__MACOSX`, `._name`) are ignored.

An APK counts as a **plugin** if it names the ATAK version it is built for (meta-data
`plugin-api`), otherwise as an **app**. Apps are ATAK itself — clients can update it from
the same place — and the companion apps some plugins bring along.

---

## 4. What is written

```
product.inf       index as text, one line per APK
product.infz      zip archive: product.inf and the icons — this is what ATAK fetches
<name>.apk        the APKs
<name>.png        their icons
```

File names are reduced to letters, digits, `.`, `_` and `-`, because ATAK puts them into
a URL unchanged.

One line of `product.inf`:

```
platform,type,package,label,version,version code,apk file,icon file,description,sha256,min sdk,tak prereq,size
Android,plugin,com.example.plugin,My Plugin,1.2.3 (abc),42,my_plugin.apk,my_plugin.png,Short description,3f5a…,24,com.atakmap.app@5.9.0.CIV,123456
```

The values come from the APK itself: package, version and minimum SDK from the manifest,
label and icon from the resources, description from the meta-data `app_desc`, and the
ATAK version the plugin was built for from the meta-data `plugin-api`. ATAK only loads
plugins built for its own version; a repository for ATAK 5.9.0 is of no use to ATAK 5.8.

An icon that is a ready picture is copied as it is. Many plugins ship theirs only as a
vector drawing, as an adaptive icon or as layers; such an icon is rendered into a PNG of
192 × 192 pixels, the way a device shows it.

---

## 5. Getting it onto the TAK Server

A TAK Server serves whatever lies in `webcontent/` below its installation folder. The
repository belongs into `webcontent/update`:

| Installation | Folder on the host | ATAK fetches from |
|---|---|---|
| Packages (rpm/deb) | `/opt/tak/webcontent/update/` | `https://SERVER:8443/update` |
| Docker | the host folder mounted at `/opt/tak/webcontent/` (mount one if there is none), plus `/update` | `https://SERVER:8443/update` |

Built elsewhere, copy the *content* of the output folder there:

```bash
scp -r update/* tak@SERVER:/opt/tak/webcontent/update/
ssh tak@SERVER 'chmod -R a+rX /opt/tak/webcontent/update'
```

The files must be readable for the user the TAK Server runs as (`tak`; in the Docker
images of tak.gov user id 1001).

**Check:** `https://SERVER:8443/update/product.infz` must download a zip file. Port
8443 asks for a client certificate, so use a browser that has one, or on the server:

```bash
curl -k --cert-type P12 --cert /opt/tak/certs/files/admin.p12:PASSWORD -o /dev/null -w '%{http_code}\n' https://localhost:8443/update/product.infz
```

The server reads these files from disk, so replacing them should not need a restart. If
the check still answers 404 after the very first copy, restart the TAK Server once.

---

## 6. Pointing ATAK at it

Once per device:

1. ATAK → **Settings** → **Tool Preferences** → **TAK Package Mgmt**.
2. Menu **⋮** → **Edit**.
3. Switch **Update Server** on and enter `https://SERVER:8443/update` as **Update Server URL**.
4. Tap **Sync** (🔄).

These are the names in ATAK 5.9; older versions name the entries slightly differently.

ATAK lists what the server offers; plugins are installed and updated from there.

**Use port 8443 of the TAK Server itself**, with the same host name or address the
device uses for its TAK connection. ATAK then uses the certificates of that connection.
A reverse proxy with a public certificate in front of the server does not work: ATAK
does not trust public certificate authorities here.

The address can also be handed out in the data package that sets up the connection, as
two entries in its `.pref` file:

```xml
<preference version="1" name="com.atakmap.app_preferences">
  <entry key="appMgmtEnableUpdateServer" class="class java.lang.Boolean">true</entry>
  <entry key="atakUpdateServerUrl" class="class java.lang.String">https://SERVER:8443/update</entry>
</preference>
```

---

## 7. Troubleshooting

| Problem | What to do |
|---------|------------|
| `no usable APK found` | The sources contain no readable APK. `takota.py list …` shows what was found and why files were skipped. |
| A plugin has no icon | The APK names none, or one this tool cannot draw; ATAK then shows a default icon. The plugin works. |
| `product.infz` is not served (404) | Wrong folder, or the TAK Server user cannot read the files (`chmod -R a+rX`). |
| ATAK shows an SSL or connection error | The URL must use port 8443 and the host of the TAK connection; see section 6. |
| ATAK shows no plugins | The URL ends in `/update`, not in `/update/product.infz`. Tap *Sync* (🔄). |
| ATAK refuses to load a plugin | It was built for another ATAK version (column *For* of `takota.py list`). |
| tkinter is missing on Linux | `sudo apt-get install python3-tk`, or use `takota.py` without a window. |
