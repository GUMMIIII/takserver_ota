# TAKOTA – ATAK-Update-Verzeichnis für den eigenen TAK Server (Deutsch)

TAKOTA macht aus einem Stapel ATAK-Plugins (APK-Dateien) den Ordner, den ein TAK Server
seinen Geräten anbietet: die APKs, ihre Symbole und die Verzeichnisdateien `product.inf`
und `product.infz`. ATAK zeigt die Plugins dann unter *TAK-Paketverwaltung* und
installiert oder aktualisiert sie über das Netz.

Gebraucht wird Python 3.8 oder neuer, sonst nichts. Die APKs werden direkt gelesen; das
Android-SDK und `aapt` sind nicht mehr nötig (bis Version 0.1 waren sie es).

---

## Inhalt

1. [Auf dem Server: ein Befehl](#1-auf-dem-server-ein-befehl)
2. [Am Arbeitsplatz: das Fenster](#2-am-arbeitsplatz-das-fenster)
3. [Was als Quelle geht](#3-was-als-quelle-geht)
4. [Was geschrieben wird](#4-was-geschrieben-wird)
5. [Auf den TAK Server bringen](#5-auf-den-tak-server-bringen)
6. [ATAK darauf zeigen lassen](#6-atak-darauf-zeigen-lassen)
7. [Fehlerbehebung](#7-fehlerbehebung)

---

## 1. Auf dem Server: ein Befehl

`takota.py` (die eine Datei genügt) und das Archiv mit den Plugins auf den Server kopieren.

```bash
python3 takota.py build --out /opt/tak/webcontent/update ATAK-CIV_5.9.0_loadout.zip
sudo chown -R tak:tak /opt/tak/webcontent/update
```

`--out` nennt den Ordner, den der Server anbietet. Er wird als Ganzes ersetzt –
vollständig oder, wenn etwas schiefgeht, gar nicht; ATAK sieht nie ein halb
geschriebenes Verzeichnis. Zum Bisherigen hinzufügen, statt es zu ersetzen:

```bash
python3 takota.py build --keep --out /opt/tak/webcontent/update neues-plugin.apk
```

ATAK unterscheidet Programme am Paketnamen, deshalb wird jedes Paket einmal angeboten:
Von mehreren Dateien mit demselben Paketnamen gewinnt die mit dem höchsten Versionscode.
Das gilt auch zwischen dem, was schon da ist, und dem, was dazukommt – und zwischen zwei
Varianten eines Programms mit gleichem Paketnamen (tak.gov liefert das UAS Tool in zwei
solchen Varianten). Der Lauf nennt jede weggelassene Datei und wogegen sie verloren hat;
soll die andere angeboten werden, nimmt man die unerwünschte Datei aus der Quelle.

Einzelne Programme wieder herausnehmen, nach Paketnamen (zeigt `takota.py list` in der
Spalte *Package*). Die übrigen APKs bleiben, wie sie sind, `product.inf` und `product.infz`
werden neu geschrieben, der Ordner in einem Schritt getauscht; mit dem letzten verschwindet
der Ordner:

```bash
python3 takota.py remove --out /opt/tak/webcontent/update com.example.plugin
```

In ein Archiv hineinsehen, ohne etwas zu schreiben:

```bash
python3 takota.py list ATAK-CIV_5.9.0_loadout.zip
```

| Option | Bedeutung |
|--------|-----------|
| `--out ORDNER` | Ordner, der zum Verzeichnis wird (als Ganzes ersetzt) |
| `--keep` | mit `--out`: die schon angebotenen APKs behalten |
| `remove PAKET …` | diese Pakete aus dem Verzeichnis in `--out` nehmen, den Rest behalten |
| `--summary DATEI` | was getan wurde, als JSON (`-` = Standardausgabe, für Skripte) |
| `--quiet` | nur Fehler ausgeben |

Der Rückgabewert ist 0 bei Erfolg und 1, wenn nichts angeboten werden konnte; der Grund
steht in einer Zeile auf der Fehlerausgabe.

---

## 2. Am Arbeitsplatz: das Fenster

**Windows** – in der PowerShell, im Ordner des Repositorys:

```powershell
.\install_windows.ps1
```

**Linux**

```bash
bash setup.sh
```

**Überall mit Python und tkinter**

```bash
python3 takota_gui.py
```

Beide Skripte prüfen nur, ob Python (unter Linux auch tkinter) vorhanden ist,
installieren es sonst und öffnen das Fenster. Im Fenster: einen Ordner mit APKs oder
ein Zip-Archiv wählen, den Ausgabeordner wählen, **Run** drücken. Bei einem Ordner mit
APKs und leerem Ausgabeordner entsteht das Verzeichnis in diesem Ordner. **Remove…**
zeigt, was das Verzeichnis im Ausgabeordner anbietet; ein oder mehrere Programme
markieren, und sie werden wieder herausgenommen (wie `takota.py remove`).

Verweigert die PowerShell das Skript: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

`build_exe.bat` baut mit PyInstaller eine einzelne `dist\TAKOTA.exe` für Rechner ohne
Python.

---

## 3. Was als Quelle geht

Beliebig gemischt:

- einzelne `.apk`-Dateien,
- Ordner (mit ihren Unterordnern),
- Zip-Archive, auch Zip-Archive in Zip-Archiven – zum Beispiel der Plugin-Download von
  [tak.gov](https://tak.gov), so wie er kommt.

Dateien, die kein APK sind, werden übersprungen und am Ende genannt. Was macOS in
Archive legt (`__MACOSX`, `._name`), wird ignoriert.

Ein APK gilt als **Plugin**, wenn es die ATAK-Version nennt, für die es gebaut ist
(Angabe `plugin-api`), sonst als **App**. Apps sind ATAK selbst – die Geräte können es so
von derselben Stelle aktualisieren – und die Begleit-Apps, die manche Plugins mitbringen.

---

## 4. Was geschrieben wird

```
product.inf       Verzeichnis als Text, eine Zeile je APK
product.infz      Zip-Archiv: product.inf und die Symbole – das holt ATAK ab
<name>.apk        die APKs
<name>.png        ihre Symbole
```

Dateinamen werden auf Buchstaben, Ziffern, `.`, `_` und `-` gekürzt, weil ATAK sie
unverändert in eine Adresse einsetzt.

Eine Zeile von `product.inf`:

```
Plattform,Art,Paketname,Name,Version,Versionscode,APK-Datei,Symbol-Datei,Beschreibung,SHA-256,Mindest-SDK,TAK-Voraussetzung,Größe
Android,plugin,com.example.plugin,Mein Plugin,1.2.3 (abc),42,mein_plugin.apk,mein_plugin.png,Kurzbeschreibung,3f5a…,24,com.atakmap.app@5.9.0.CIV,123456
```

Die Werte stammen aus dem APK selbst: Paketname, Version und Mindest-SDK aus dem
Manifest, Name und Symbol aus den Ressourcen, die Beschreibung aus der Angabe
`app_desc` und die ATAK-Version, für die das Plugin gebaut ist, aus der Angabe
`plugin-api`. ATAK lädt nur Plugins, die für die eigene Version gebaut sind; ein
Verzeichnis für ATAK 5.9.0 nützt einem ATAK 5.8 nichts.

Ein Symbol, das als fertiges Bild im APK liegt, wird unverändert übernommen. Viele
Plugins bringen ihres nur als Vektorzeichnung, als adaptives Symbol oder in Ebenen mit;
ein solches Symbol wird zu einem PNG mit 192 × 192 Pixeln gerechnet, so wie ein Gerät es
zeigt.

---

## 5. Auf den TAK Server bringen

Ein TAK Server liefert aus, was in `webcontent/` unter seinem Installationsordner liegt.
Das Verzeichnis gehört nach `webcontent/update`:

| Installation | Ordner auf dem Host | ATAK holt von |
|---|---|---|
| Pakete (rpm/deb) | `/opt/tak/webcontent/update/` | `https://SERVER:8443/update` |
| Docker | der Host-Ordner, der nach `/opt/tak/webcontent/` eingehängt ist (sonst einen einhängen), darin `update` | `https://SERVER:8443/update` |

Woanders gebaut, den *Inhalt* des Ausgabeordners dorthin kopieren:

```bash
scp -r update/* tak@SERVER:/opt/tak/webcontent/update/
ssh tak@SERVER 'chmod -R a+rX /opt/tak/webcontent/update'
```

Die Dateien müssen für den Nutzer lesbar sein, unter dem der TAK Server läuft (`tak`;
in den Docker-Images von tak.gov die Nutzernummer 1001).

**Prüfen:** `https://SERVER:8443/update/product.infz` muss eine Zip-Datei liefern.
Port 8443 verlangt ein Client-Zertifikat, also einen Browser nehmen, der eines hat,
oder auf dem Server:

```bash
curl -k --cert-type P12 --cert /opt/tak/certs/files/admin.p12:KENNWORT -o /dev/null -w '%{http_code}\n' https://localhost:8443/update/product.infz
```

Der Server liest diese Dateien von der Platte; nach dem Austauschen sollte deshalb kein
Neustart nötig sein. Antwortet die Prüfung nach dem allerersten Kopieren noch mit 404,
den TAK Server einmal neu starten.

---

## 6. ATAK darauf zeigen lassen

Einmal je Gerät:

1. ATAK → **Einstellungen** → **Werkzeugeinstellungen** → **TAK-Paketverwaltung**.
2. Menü **⋮** → **Bearbeiten**.
3. **Update-Server** einschalten und als **Update-Server-URL** `https://SERVER:8443/update`
   eintragen.
4. **Synchronisieren** (🔄) antippen.

So heißen die Einträge in ATAK 5.9 auf Deutsch (englisch: *Tool Preferences* → *TAK
Package Mgmt* → *Edit* → *Update Server* → *Sync*); ältere Versionen benennen sie etwas
anders.

ATAK zeigt, was der Server anbietet; Plugins werden von dort installiert und
aktualisiert.

**Port 8443 des TAK Servers selbst verwenden**, mit demselben Namen oder derselben
Adresse, die das Gerät für seine TAK-Verbindung nutzt. ATAK nimmt dann die Zertifikate
dieser Verbindung. Ein vorgeschalteter Proxy mit öffentlichem Zertifikat funktioniert
nicht: ATAK vertraut hier keinen öffentlichen Zertifizierungsstellen.

Die Adresse lässt sich auch mit dem Datenpaket ausgeben, das die Verbindung einrichtet –
zwei Einträge in dessen `.pref`-Datei:

```xml
<preference version="1" name="com.atakmap.app_preferences">
  <entry key="appMgmtEnableUpdateServer" class="class java.lang.Boolean">true</entry>
  <entry key="atakUpdateServerUrl" class="class java.lang.String">https://SERVER:8443/update</entry>
</preference>
```

---

## 7. Fehlerbehebung

| Problem | Was tun |
|---------|---------|
| `no usable APK found` | Die Quellen enthalten kein lesbares APK. `takota.py list …` zeigt, was gefunden und warum etwas übersprungen wurde. |
| Ein Plugin hat kein Symbol | Das APK nennt keines oder eines, das dieses Werkzeug nicht zeichnen kann; ATAK zeigt dann ein Standardsymbol. Das Plugin funktioniert. |
| `product.infz` wird nicht ausgeliefert (404) | Falscher Ordner, oder der Nutzer des TAK Servers kann die Dateien nicht lesen (`chmod -R a+rX`). |
| ATAK meldet einen SSL- oder Verbindungsfehler | Die Adresse muss Port 8443 und den Namen der TAK-Verbindung verwenden; siehe Abschnitt 6. |
| ATAK zeigt keine Plugins | Die Adresse endet auf `/update`, nicht auf `/update/product.infz`. *Synchronisieren* (🔄) antippen. |
| ATAK lädt ein Plugin nicht | Es ist für eine andere ATAK-Version gebaut (Spalte *For* von `takota.py list`). |
| tkinter fehlt unter Linux | `sudo apt-get install python3-tk`, oder `takota.py` ohne Fenster verwenden. |
