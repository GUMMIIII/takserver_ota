# TAKOTA – ATAK update repository for your TAK Server

[![License: AGPL v3](https://img.shields.io/github/license/GUMMIIII/takserver_ota?color=blue)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/GUMMIIII/takserver_ota?label=release)](https://github.com/GUMMIIII/takserver_ota/releases)
[![Last Commit](https://img.shields.io/github/last-commit/GUMMIIII/takserver_ota)](https://github.com/GUMMIIII/takserver_ota/commits/main)
[![Issues](https://img.shields.io/github/issues/GUMMIIII/takserver_ota)](https://github.com/GUMMIIII/takserver_ota/issues)
[![Stars](https://img.shields.io/github/stars/GUMMIIII/takserver_ota?style=social)](https://github.com/GUMMIIII/takserver_ota/stargazers)

Turn ATAK plugin APKs — or the zip archive they came in — into the folder a TAK Server offers to its clients: the APKs, their icons, `product.inf` and `product.infz`. ATAK then installs and updates the plugins over the air.

One file, Python 3.8+, no Android SDK and no `aapt`: the APKs are read directly.

---

## A note from the maintainer

Hey — this is a hobby tool I built to automate plugin packaging for my own civTAK deployment and decided to publish in case it helps others running similar setups. It works for me, but I'm one person: expect bugs, rough edges, and undocumented assumptions baked into the code.

If you run into problems or have ideas, please open an [issue](https://github.com/GUMMIIII/takserver_ota/issues) — I read all of them and I'm genuinely happy to get feedback, both bug reports and suggestions.

I'll try to respond within a few days. Bigger changes (new features, refactors) might take longer depending on how much free-time work they need, but they're not off the table.

---

## Documentation

| Language | Link |
|----------|------|
| English  | [EN_README.md](EN_README.md) |
| Deutsch  | [DEU_README.md](DEU_README.md) |

---

## Quick Start

**On the server**
```bash
python3 takota.py build --out /opt/tak/webcontent/update ATAK-CIV_5.9.0_loadout.zip
```

**Look into an archive first**
```bash
python3 takota.py list ATAK-CIV_5.9.0_loadout.zip
```

**Take one plugin off again**
```bash
python3 takota.py remove --out /opt/tak/webcontent/update com.example.plugin
```

**With a window** — Windows: `.\install_windows.ps1` · Linux: `bash setup.sh` · anywhere: `python3 takota_gui.py`

ATAK fetches the result from `https://SERVER:8443/update` (*Settings → Tool Preferences → TAK Package Mgmt → Update Server*). Use port 8443 of the TAK Server itself: ATAK relies on the certificates of its TAK connection and does not accept a public certificate from a reverse proxy in front.

---

## Development

```bash
python3 -m unittest discover -s tests
```

The tests write their own small APKs in the binary formats of the Android build tools ([tests/apkbuilder.py](tests/apkbuilder.py)); no real plugin is part of this repository.

---

## License

[AGPL-3.0](LICENSE)
