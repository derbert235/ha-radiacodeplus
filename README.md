# RadiaCodePlus – Home Assistant Integration für RadiaCode-Strahlungsmessgeräte

Eine lokale Bluetooth-LE-Integration für RadiaCode-10x-Geräte (RC-100, RC-101, RC-102, RC-103, RC-106, RC-110 …) direkt in Home Assistant – ohne Cloud, ohne App.

**Sprache:** Deutsch (README) · EN (English section below)

---

## Funktionen

| Entität | Beschreibung |
|---|---|
| Sensor: Zählrate | Counts per Second (CPS) |
| Sensor: Dosisrate | µSv/h oder µR/h (einstellbar) |
| Sensor: Akkumulierte Dosis | Seit letzte Reset |
| Sensor: Batterie | Ladestand in % |
| Sensor: Gerätetemperatur | °C |
| Sensor: Spektrum | Gesamte Counts + Attribute: 128-Kanal-Zählungen, Peak-Kanal/-Energie (keV), Live-Zeit |
| Binary-Sensor: Alarm Stufe 1/2 | Vergleicht Messwerte mit den am Gerät konfigurierten Schwellwerten |
| Button: Dosis zurücksetzen | Setzt den Akkumulationszähler des Geräts zurück |
| Button: Spektrum zurücksetzen | Setzt den Spektrumspeicher zurück |

- **Automatische Bluetooth-Entdeckung** über Home Assistants Bluetooth-Stack – funktioniert auch mit **ESPHome-Bluetooth-Proxies** (Bluetooth Proxies).
- **Abfrageintervall beim Einrichten einstellbar** (Standard: **60 Sekunden**), später unter *Integration → Optionen* änderbar; ebenso Spektrum- und Battery-Intervall.
- Optional: Geräteuhr beim Verbinden auf HA-Zeit setzen (nützlich, wenn die RadiaCode-App die Uhr auf UTC gesetzt hat).
- Unterstützt **aktuelle Firmware (≥ 4.8)** mit direkten Realtime-Registern **und ältere Firmware** (z. B. RC-103 mit 4.15 oder RC-100) über die `DATA_BUF`-Records – die Integration erkennt das automatisch und nutzt Temperatur-Register, soweit vorhanden.

## Voraussetzungen

- Home Assistant ≥ 2024.6 (getestet und entwickelt mit **2026.11**)
- Bluetooth-Adapter am HA-Host **oder** ESPHome-Bluetooth-Proxy
- RadiaCode-Gerät eingeschaltet (Gerät benötigt kein Passwort / Pairing)

## Installation

### Manuell (empfohlen für eigene Tests)

1. Erzeuge die saubere Version:
   ```bash
   python3 tools/release.py
   ```
   Das erstellt `dist/radiacodeplus-<version>.zip` (und einen Ordner) **ohne**
   `__pycache__`, `.DS_Store` o. Ä. – genau so kann man ihn direkt kopieren.
2. Kopiere den Ordner `radiacodeplus` aus dem ZIP in dein Home-Assistant-`custom_components`-Verzeichnis.
   (Wenn bereits ein Ordner `radiacodeplus` dort liegt: vorher löschen,
   insbesondere dessen `__pycache__`.)
3. Starte Home Assistant neu.
4. **Einstellungen → Geräte & Dienste → Integration hinzufügen → „RadiaCodePlus“**.
   Das Gerät wird meist automatisch erkannt; alternativ Adresse manuell eintragen
   (MAC-Adresse unter Linux/Windows, CoreBluetooth-UUID unter macOS).

### HACS
1. HACS → Integrationen → ⋮ → **Custom Repository** hinzufügen:
   `https://github.com/derbert235/ha-radiacodeplus`
2. „RadiaCodePlus“ installieren, HA neu starten.

## Entities im Überblick

Nach dem ersten Update erscheinen alle Entities unter einem gemeinsamen Gerät.
Die Entity-IDs folgen dem neuen Home-Assistant-Schema *Gerätename + Entität*:
`sensor.<gerätename>_count_rate`, `sensor.<gerätename>_dose_rate`, …
Beispiel: für ein Gerät namens „Lab-RC-103“ → `sensor.lab_rc_103_dose_rate`.
Der Anzeigename („Zählrate“, „Dosisrate“, …) kommt aus den Übersetzungen.

Die Spektrum-Entity liefert das vollständige 128-Kanal-Spektrum als Attribut `counts` – ideal für Dashboards oder Automationen:

```yaml
- type: gauge
  entity: sensor.lab_rc_103_dose_rate
  min: 0
  max: 10
- type: sensor
  entity: sensor.lab_rc_103_count_rate
  graph: true
```

Beispiel für die Peak-Energie:
```yaml
{{ state_attr('sensor.lab_rc_103_spectrum_total_counts', 'peak_energy_keV') }} keV
```

### Display im Original-Look

`examples/led_display.yaml` baut das LCD-Display des RC-10x nach: Uhrzeit,
Temperatur, Alarm-/Connect-Status, die große Zählrate in CPS als Pixelzahlen,
±-Unsicherheit (Poisson-Statistik) und der Batterie-Balken – alles in
Pixel-Optik (🟩 Hintergrund, ⬛ leuchtende Pixel). Darunter das 128-Kanal-Spektrum
als 16 × 8 LED-Matrix und eine **Identitätskarte** mit Name, Modell, Firmware,
Seriennummer und Bluetooth-Adresse des Detektors. Einfach als Rohkonfiguration (YAML) in ein Lovelace-Dashboard
kopieren und die Entity-IDs an den eigenen Gerätenamen anpassen.

### Variante: Lovelace-Karte (JS)

`www/radiacode-display-card.js` ist derselbe LCD-Nachbau als **echte
Lovelace-Karte** (Custom Element): Sie liest `hass.states` direkt – kein
Token, kein Polling, keine iframe-Hacks – und erkennt die RadiaCode-Entities
automatisch (deutsche und englische Entity-Namen). Installation:

1. `www/radiacode-display-card.js` nach `<HA-Config>/www/` kopieren.
2. Dashboard bearbeiten → Ressourcen → „JavaScript-Modul“ hinzufügen:
   `/local/radiacode-display-card.js`
3. Karte einfügen (siehe `examples/radiacode_display_card.yaml`):

   ```yaml
   type: custom:radiacode-display-card
   entity: treppe_radiacode_103_rc_103_008574  # optional (Auto-Erkennung)
   title: Treppe                                # optional
   ```

Mit `spectrum: false` bzw. `ident: false` lassen sich die unteren Panels
ausblenden. Schlaf- und Alarm-Zustand übernimmt die Karte automatisch.

### Variante: HTML-Seite (einfache iframe-Karte)

`www/radiacode_display.html` ist derselbe LCD-Nachbau als **selbstständige
HTML-Seite**: echte Pixel-Matrix auf Canvas (statt Emoji-Blöcken), Geister-
Segmente wie auf einem echten LCD, Spektrum mit Energie-Achse (keV) und
Peak-Markierung, Geräte-Identität und Schlaf-Erkennung (Werte bleiben beim
Schlafen des Geräts sichtbar, Display dimmt). Die Seite holt die Werte per
REST-API aus Home Assistant und wird als **ganz einfache iframe-Karte**
eingebunden – keine Jinja-Template-Logik:

1. `www/radiacode_display.html` nach `<HA-Config>/www/` kopieren.
2. Long-Lived-Token erstellen (Benutzerprofil → Sicherheit →
   „Token für langjährigen Zugriff“).
3. Karte einfügen (siehe `examples/radiacode_display_card.yaml`):

   ```yaml
   type: iframe
   url: >-
     /local/radiacode_display.html?entity=treppe_radiacode_103_rc_103_008574&token=DEIN_TOKEN
   aspect_ratio: 95%
   ```

Ohne `entity=` durchsucht die Seite automatisch alle `radiacode`-Entities
(deutsche und englische Entity-Namen werden erkannt). Ohne HA-Verbindung
lässt sich die Seite im Browser mit `?demo=1` in einem Demo-Modus mit
simulierten Messwerten anschauen; URL, Token, Präfix und Intervall lassen
sich auch über das Zahnrad-Symbol in der Seite speichern (localStorage).

## Entwicklung & GitHub

Repository: **https://github.com/derbert235/ha-radiacodeplus**

```bash
git clone https://github.com/derbert235/ha-radiacodeplus.git
cd ha-radiacodeplus
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

python -m pytest tests                        # Decoder + Protokolltests
python tests/test_ha_integration.py           # Integration in einer echten HA-Instanz
python tests/test_ha_integration.py --live    # mit echtem, eingeschaltetem Gerät
python tools/release.py                       # saubere ZIP für custom_components
```

Der Ordner `dist/radiacodeplus-<version>.zip` enthält genau die Dateien, die in
`custom_components/` kopiert werden (ohne `__pycache__`).

## Live-Test ohne Home Assistant

Zum Debuggen (direkt vom Rechner, benötigt `bleak`):

```bash
pip install bleak
python3 tools/radiacode_test.py --scan                 # alle BLE-Geräte in Reichweite anzeigen
python3 tools/radiacode_test.py                       # scannt automatisch
python3 tools/radiacode_test.py --address AA:BB:CC:DD:EE:FF
python3 tools/debug_raw.py                            # Rohprotokoll mitschneiden
```

## Fehlerbehebung

- **Gerät wird nicht gefunden:** Bluetooth-Adapter vorhanden? Gerät eingeschaltet? Bei ESPHome-Proxies sicherstellen, dass der Proxy aktiv gescannt wird.
- **Dosisrate unplausibly hoch/niedrig:** Das Gerät speichert intern µR. 100 µR = 1 µSv. In den Optionen die Einheit umstellen.
- **Verbindung bricht ab:** BLE ist empfindlich; die Integration trennt und verbindet automatisch. Reichweite/Interferenzen prüfen.
- **Firmware zu alt (< 4.8):** Dann werden Zählrate, Dosis und Batterie aus `DATA_BUF` gelesen (getestet mit RC-103, Firmware 4.14/4.15); die Alarm-Sensoren existieren immer, zeigen `unknown`, wenn im Gerät keine Alarm-Register gesetzt sind.
- **Batterie und Akkumulierte Dosis bleiben `unknown`:** Diese beiden Werte gibt es nur im `RareData`-Record von `DATA_BUF` –kein Register. Das Gerät schreibt ihn sehr selten (ca. einmal pro Minute, teils nur alle mehreren Minuten) und liefert pro Anfrage nur ein ~1 KB-Fenster. Die Integration liest deshalb mehrere Fenster hintereinander, solange die Werte fehlen, und merkt sich danach den letzten bekannten Wert. Zur Diagnose: Entity **Zählrate** öffnen → Attribute → `data_buf_records`. Steht dort nur `["RealTimeData", "RawData"]`, hat das Gerät in diesem Fenster keinen `RareData`-Record geschickt; Abfrageintervall verkürzen oder am Gerät die Taste drücken (Gerät wachen lassen), bis `RareData` erscheint.

## Protokoll (Kurzfassung)

Details in [docs/PROTOCOL.md](docs/PROTOCOL.md). Kurz: Alle RadiaCode-Geräte senden denselben Service (`e63215e5-…`) mit zwei Characteriken (Schreiben/Benachrichtigen). Befehle sind little-endian: `<uint32 Länge><uint16 Kommando><uint8 0><uint8 Sequenz><Argumente>`, Antworten kommen als Notify-Fragmente (max. 18 Bytes/Stück) mit Längepräfix. Messwerte kommen aus den Registern `CPS` (0x8020), `DR_uR_h` (0x8021), `DS_uR` (0x8022), `TEMP_degC` (0x8024) bzw. auf älteren Firmware-Versionen aus `DATA_BUF` (VS 0x0100).

## Entwickler & Credits

- **Entwickler / Maintainer:** [@derbert235](https://github.com/derbert235)
- **Protokoll- und Code-Entwicklung:** Qwen3.8-Flash-Next Q2_0 (Strata)
- Protokollwissen basiert auf der Community-Reverse-Engineering-Arbeit rund um die [radiacode Python-Bibliothek](https://github.com/cdump/radiacode) und die HA-Community-Integrationen.
- Lizenz: MIT.

**Sicherheitshinweis:** Diese Integration ist für Mess- und Anzeigezwecke gedacht. Sie ist kein zertifiziertes Strahlungsmonitoring; verlässliche Strahlungsmessungen erfordern geeignete, kalibrierte Geräte.

---

## English (short)

RadiaCodePlus reads RadiaCode-10x Geiger counters/spectrometers (RC-100, RC-101, RC-103, …) over Bluetooth LE using Home Assistant's native Bluetooth stack (ESPHome proxies supported). It exposes count rate (CPS), dose rate (µSv/h), accumulated dose, battery, temperature, a spectrum sensor (128 channels as attribute) and alarm binary sensors, plus reset buttons. Modern firmware (≥ 4.8) uses real-time registers; older firmware (e.g. RC-100) is auto-detected and read via the buffered record stream.
