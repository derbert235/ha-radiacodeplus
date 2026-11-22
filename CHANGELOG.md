# Changelog

## 0.4.2

- **DATA_BUF-Entwässerung:** `read_data_buf()` liest jetzt mehrere ~1 KB-Fenster
  hintereinander (bis zu 3), solange Batterie oder akkumulierte Dosis noch
  unbekannt sind. Der `seq`-Zähler wird geprüft: sendet das Gerät dasselbe
  Fenster erneut, bricht die Schleife sofort ab (keine unnötigen BLE-Reads).
- **RareData-Diagnose:** Jedes Entity exposing hat jetzt das Attribut
  `data_buf_records` (z. B. `["RealTimeData", "RawData", "RareData"]`). Damit
  lässt sich in Home Assistant direkt sehen, ob das Gerät Batterie/Akkumulation
  überhaupt liefert.
- **Coordinator aufgeräumt:** ein einheitlicher Pfad für Realtime-Register und
  DATA_BUF-Auffüllung; Werte aus VSFR-Registern werden nicht mehr von
  DATA_BUF-Records überschrieben.
- Dashboard: LCD-Rahmen wird dynamisch berechnet, Batterie-Balken korrigiert
  (5 Reihen statt hartcodierter Voll-Reihe), Spektrum-Matrix mit √-Skala,
  Peak-Kanal- und Peak-Energie-Info.
- Tests: Mock-Protokoll testet Fenster-Entwässerung und "Fenster wiederholt sich"
  (8 pytest-Tests + 3 HA-Integrationsläufe grün).

## 0.4.1

- **Fix:** Die Sensor-Plattform konnte nicht eingerichtet werden, wenn die
  Firmware Dosiswerte nicht liefert (`NoneType * float` in `sensor.py`) –
  dadurch fehlten alle sechs Mess-Sensoren. Die Plattform richtet jetzt immer
  alle Entities ein; fehlende Werte erscheinen als `unknown`.
- **Fix:** Bei Firmware mit Realtime-Registern, aber ohne Dosis-Register
  (z. B. 4.15) werden Dosis, Akkumulation und Batterie automatisch aus dem
  `DATA_BUF`-Stream ergänzt.
- Temperatur wird auf 2 Nachkommastellen gerundet; Dosis auf 4.
- `examples/led_display.yaml` an die reale Instanz angepasst (per MCP ausgelesen):
  Präfix `office_radiacode_103_rc_103_008574`, deutsche Entity-IDs
  (`_zahlrate`, `_dosisrate`, `_akkumulierte_dosis`, `_batterie`,
  `_geratetemperatur`, `_spektrum_gesamtkennzahlen`, `_alarm_stufe_1/2`),
  automatischer Fallback auf die englischen IDs.

## 0.4.0

- Abfrageintervall (1–600 s, Standard **60 s**) ist direkt im Einrichtungs-Assistenten einstellbar.
- Home Assistant 2026.11-kompatibel (`UpdateFailed`, `PERCENTAGE`, `entity_description`,
  `coordinator`, `extra_state_attributes`, `has_entity_name`).
- End-to-End-Test in einer echten HA-Instanz (`tests/test_ha_integration.py`, optional `--live`).
- Scan-Modus im Testtool: `python3 tools/radiacode_test.py --scan` listet alle BLE-Geräte
  in Reichweite und markiert RadiaCode-Detektoren (nützlich, wenn HA das Gerät nicht findet).
- CI-Workflow, CODEOWNERS, `requirements-dev.txt`.
- LCD-Display-Dashboard (`examples/led_display.yaml`) im Stil des Original-Displays:
  große CPS-Pixelzahl, Uhrzeit, Temperatur, Alarm/Connect-Icons, ±-Unsicherheit,
  Batterie-Balken – zusätzlich das Spektrum als 16 × 8 Pixel-Matrix.
- Geräte-Identität (Name, Modell, Firmware, Seriennummer, Bluetooth-Adresse) als
  Entity-Attribute und als eigene Dashboard-Karte; Seriennummer jetzt auch im
  Geräte-Registry.
- Deduplizierung bei rotierenden BLE-Adressen: wird dasselbe Gerät unter einer
  neuen Adresse entdeckt, aktualisiert der vorhandene Eintrag seine Adresse
  statt eine Doppel-Entry anzulegen (BLE erlaubt nur eine Verbindung pro Gerät).
- Entities verschwinden nicht mehr, wenn das Gerät schläft: sie behalten den
  letzten bekannten Wert, und ein `device_online`-Attribut zeigt den
  Verbindungsstatus (auch im Dashboard-Display und der Identitätskarte).
- Alle 10 Entities (6 Sensoren, 2 Alarm-Binary-Sensoren, 2 Reset-Buttons)
  werden jetzt immer angelegt – Alarm-Sensoren zeigen `unknown`, wenn die
  Firmware (z. B. 4.15) keine Alarm-Register meldet, statt zu fehlen.
- DATA_BUF-Decoder an den Referenz-Decoder (cdump/radiacode) angeglichen:
  DoseRateDB (gid 2), UserData (gid 4) und ScheduleData (gid 5) werden jetzt
  korrekt als 16-Byte-Records geparst und liefern zusätzlich Zählrate und
  Dosisrate; gid 8/9 (RawCountRate/RawDoseRate) werden ausgewertet. Die
  Sequenznummern der Records werden geprüft, ein abgeschnittenes Fenster
  produziert keine Fehlwerte. Debug-Log zeigt jetzt bei jedem Poll die
  gelesenen Messwerte.

## 0.3.0

- Saubere Release-Pakete über `tools/release.py` (ohne `__pycache__`).
- Automatische Erkennung alter Firmware (RC-103 4.14, RC-100): Zählrate, Dosis und
  Batterie aus `DATA_BUF`, Temperatur über das `TEMP_degC`-Register.
- Korrekte `GET_VERSION`-Analyse (längenpräfixierte Strings) und teilweise gültige
  SFR-Batch-Antworten.
