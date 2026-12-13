# Security Policy

## Reporting a Vulnerability

If you find a security issue in TAKOTA, **please do not open a public GitHub issue**. Instead, report it privately so it can be fixed before details become public.

### Preferred: GitHub Security Advisory

Use the **[private vulnerability reporting form](https://github.com/GUMMIIII/takserver_ota/security/advisories/new)** on this repository. This routes directly to the maintainer and lets us track the fix without exposing the issue.

### Alternative

If GitHub advisories are not an option for you, open a regular issue titled `Security: please contact me` (without any technical detail) and I'll reach out so we can move the conversation to a private channel.

## What to include in a report

- Affected component (e.g. `takota.py`, `takota_gui.py`, `install_windows.ps1`, `setup.sh`, `build_exe.bat`)
- Affected version / commit hash
- Steps to reproduce — or a minimal proof-of-concept
- Impact: what an attacker could do with this (e.g. a crafted archive or APK that makes TAKOTA write outside its output folder or run code on the host, malicious APK content reaching ATAK clients via a tampered `product.infz`)
- Suggested fix, if you have one

## What to expect

This is a solo-maintained hobby project. I aim to:

- Acknowledge your report within a few days
- Assess and triage within a week
- Ship a fix as soon as I reasonably can — critical issues take priority over feature work

I'll credit you in the changelog and release notes unless you ask me not to. Once the fix is released, the vulnerability details can be made public.

## Scope

This policy covers the code in this repository — `takota.py`, the window, the setup scripts and the Windows installer. TAKOTA unpacks archives and reads APKs that come from elsewhere, often as root on a server; a file that makes it misbehave is in scope. Vulnerabilities in upstream components (Python, tkinter, TAK Server itself) should be reported to those projects directly.

## Out of scope

- What the APKs themselves do on the devices: TAKOTA lists and offers them, it does not vet them. Only offer plugins from a source you trust.
- Issues that require an attacker to already have local execution on the machine running TAKOTA
- Generic Python supply-chain concerns covered by Dependabot
