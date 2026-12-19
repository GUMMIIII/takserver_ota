# Changelog

All notable changes to this project will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### Planned

- Tracking ideas? Open a [feature request](https://github.com/GUMMIIII/takserver_ota/issues/new?template=feature_request.yml).

---

## [0.3.1] – 2026-12-19

### Added

- **Window: "Remove…"** lists what the repository in the output folder offers and takes the
  selected products off again (the same as `takota.py remove`), with a confirmation that names
  them and warns about other files in the folder.

### Fixed

- Window: the worker thread no longer calls Tk itself; log lines and the end of a run go
  through a queue the window empties. Tk is not safe to use from another thread (a call from
  there can fail with "main thread is not in main loop"), and an unexpected error no longer
  leaves the buttons switched off.

---

## [0.3.0] – 2026-12-19

### Added

- **`takota.py remove`: take single products off the repository again**, by package name:
  `python3 takota.py remove --out /opt/tak/webcontent/update com.example.plugin` (several
  names at once are fine). The other APKs stay untouched, `product.inf` and `product.infz`
  are written anew and the folder is swapped in one step — complete or not at all. A name
  that is not offered changes nothing; removing the last product removes the folder.

---

## [0.2.0] – 2026-12-13

### Added

- **`takota.py`: the whole job as one file and one command**, for servers and scripts:
  `python3 takota.py build --out /opt/tak/webcontent/update plugins.zip`. Sources can be
  APK files, folders and zip archives (also zips inside zips), in any mix. `takota.py list`
  shows what an archive contains without writing anything; `--summary` writes what was done
  as JSON.
- **No Android SDK, no `aapt`.** The APKs are read directly: binary `AndroidManifest.xml`
  and `resources.arsc`. Label, icon and description are resolved from the resources.
  Python 3.8+ is the only requirement.
- **Icons that are not a ready picture are rendered.** Many plugins ship their icon only
  as a vector drawing; so far they appeared without one. Drawings (paths with curves and
  arcs, fills, gradients, lines, groups, clip paths), adaptive icons (background and
  foreground, cut to what a device shows) and layered icons (colour, drawing, PNG) now
  become a 192 × 192 PNG. A layer in a format that cannot be read here (WebP, JPEG) is
  taken as it is.
- The output folder is replaced as a whole, completely or not at all (`--out`); `--keep`
  adds to what is already offered. Of several files with one package name the one with
  the highest version code is offered; the run names each file it left out and what it
  lost to, also when two variants of a product share a package name.
- Entries get the type they have: `plugin` for what names the ATAK version it is built for
  (meta-data `plugin-api`), `app` for ATAK itself and for companion apps. So far everything
  was listed as `plugin`.
- Tests (`python3 -m unittest discover -s tests`) with a small writer for APKs in the binary
  formats of the build tools, and a CI workflow.

### Changed

- The window (`takota_gui.py`) now sits on top of `takota.py`: source can be a folder or a
  zip archive, the output folder is free to choose, the `aapt` fields are gone.
- `setup.sh` and `install_windows.ps1` only make sure Python (and tkinter) is there.
- File names in the repository are reduced to letters, digits, `.`, `_` and `-`: ATAK puts
  them into a URL unchanged, a blank in a name broke the download.
- Commas and line breaks are removed from label and description as well (so far from the
  description only); a comma in a label shifted every following column of `product.inf`.
- Documentation rewritten around the command; the sections about the former companion
  repository are gone (it is no longer public).

### Fixed

- `setup.sh --headless` never worked: it called `takota_gui.py` with options that program
  did not know, and the program needed a display to start at all. It now hands its
  arguments to `takota.py`.
- An APK whose launcher icon is an adaptive icon got an XML file under the name `.png`.
- A damaged APK in the folder stopped the whole run; it is now skipped and named.

---

## [0.1.2] – 2026-05-24

### Documented

- **ATAK Update-Server URL must use port `:8443`** in all three READMEs (`README.md`, `EN_README.md`, `DEU_README.md`) — both for the Vanilla-TAKServer variant and the TAKSERVER_MDM variant. Added an explicit warning explaining the reason: ATAK has its own internal trust-store containing only the TAKServer-internal `KOMMSca` CA (via `user.p12` / `truststore-tak.p12`), so it does not trust Let's Encrypt or any other public CA. Going through TAKSERVER_MDM's nginx on port 443 fails with "socket is closed" during the TLS handshake. The direct `:8443` connection presents a KOMMSca-signed cert that every ATAK client accepts.

### Notes

Documentation-only — no code changes. The TAKOTA tool itself works the same as in v0.1.1.

---

## [0.1.1] – 2026-05-24

### Documented

- **TAKSERVER_MDM-specific deployment path** added to `README.md`, `EN_README.md`, and `DEU_README.md`. Section 6 ("Upload to your civTAK Server") now has two clearly separated variants:
  - **Option A — Vanilla TAKServer:** unchanged, `/opt/tak/webcontent/update/` with `tak:tak` ownership.
  - **Option B — [TAKSERVER_MDM](https://github.com/GUMMIIII/TAKSERVER_MDM):** host path is `/opt/komms-data/tak/webcontent/update/`, no `chown` needed (container runs as root), ATAK pulls from `https://tak.DOMAIN/update`. Calls out the v0.0.15 nginx `/update/` Authelia bypass so operators understand why this works without an SSO cookie.
- README hub now shows a comparison table for both deployment variants and links straight into the TAKSERVER_MDM README section.

### Notes

Documentation-only — no code changes. Existing TAKOTA installs work the same as before.

---

## [0.1.0] – 2026-05-24

### Added

- **LICENSE** — AGPL-3.0 (symmetrical with the companion [TAKSERVER_MDM](https://github.com/GUMMIIII/TAKSERVER_MDM) repo). Until this release, no license was declared, meaning the code was effectively "all rights reserved" under default GitHub terms.
- **SECURITY.md** — private vulnerability reporting policy via GitHub Security Advisory.
- **Issue templates** — structured bug-report and feature-request forms under `.github/ISSUE_TEMPLATE/`, plus quick-links to the Security Advisory and the companion TAKSERVER_MDM repo.
- **README badges** — license, latest release, last commit, open issues, GitHub stars.
- **README "A note from the maintainer"** — sets expectations: solo-maintained hobby project, feedback welcome, response within a few days.
- **README Companion section** — references [TAKSERVER_MDM](https://github.com/GUMMIIII/TAKSERVER_MDM) for users who want the full TAKServer + MDM platform that TAKOTA plugs into.
- **`.gitignore`** — Python (`__pycache__/`, `*.pyc`), PyInstaller (`build/`, `dist/`, `*.spec`, `*.exe`), virtual environments, editor / OS junk, and TAKOTA-specific drop-in artifacts (`*.apk`, `product.inf`, `product.infz`) so accidentally-staged plugins or generated bundles cannot land in the repo.

### Notes

This is the first tagged release. The code itself is unchanged from the pre-tag state — this release marks the repository going through a public-readiness polish pass.
