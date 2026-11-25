# Changelog

## 0.5.0

- **Batterie-Sensor:** Der Decoder verwirft keinen Messwert mehr, wenn der
  Fuel-Gauge 0 meldet, und der Coordinator merkt sich den letzten bekannten
  Wert für die weiteren Zyklen. Die in 0.3.0 für den RC-103 (FW 4.14)
  beschriebene Batterie-Abfrage aus `DATA_BUF` war nie verifiziert; der
  Sensor blieb dadurch in der Praxis dauerhaft `unknown`. Werte über 150 %
  (zerstörte/abgeschnittene Streams) werden verworfen, der letzte valide Wert
  weiter angezeigt.
- Die Option `battery_interval` hat keinen Einfluss mehr und wird im
  Options-Dialog nur noch aus Kompatibilitätsgründen angeboten.
- **Temperatur (ältere Firmware):** Der Rohwert aus `DATA_BUF` wird jetzt
  vorzeichenbehaftet (int16) gedeutet, statt als 32-Bit-Float – negative
  Temperaturen sind kein Ausreißer mehr (vorher z. B. −25 °C ≈ 600 °C).
- **Neuer Schalter: Indikator-LED** (`switch.…_indicator_led`) – schaltet die
  Bestrahlungs-LED über das `DEVICE_CTRL`-Register (Bit 3) ein und aus. Der
  Schalter wird nur angelegt, wenn die Geräte-Firmware das Register
  bereitstellt (z. B. ältere Firmware: kein Schalter). Es wird ausschließlich
  dieses Bit umgestellt, alle anderen Einstellbits bleiben unberührt.
- **Stabilere Bluetooth-Verbindung:**
  - Verbindet das Gerät während eines laufenden Befehls ab, schlägt dieser
    sofort fehl (Millisekunden statt bis zu 10 s Wartezeit).
  - Nach zwei aufeinanderfolgenden Fehlern wird das Polling-Intervall
    verdoppelt, bis zu dreimal hintereinander (maximal achtfach,
    Obergrenze 10 min) und nach dem ersten Erfolg wieder zurückgesetzt –
    statt bei jedem Zykel neu zu verbinden, wenn das Gerät aus der
    Reichweite geht oder ausgeschaltet ist.
  - Verbindungs- und Probe-Fehler im Coordinator werden jetzt zuverlässig als
    fehlgeschlagener Zyklus behandelt; ein defekter GATT-Client wird
    verworfen und im nächsten Zyklus frisch aufgebaut.

## 0.4.0

- Abfrageintervall (1–600 s, Standard **60 s**) ist direkt im Einrichtungs-Assistenten einstellbar.
- Home Assistant 2026.11-kompatibel (`UpdateFailed`, `PERCENTAGE`, `entity_description`,
  `coordinator`, `extra_state_attributes`, `has_entity_name`).
- End-to-End-Test in einer echten HA-Instanz (`tests/test_ha_integration.py`, optional `--live`).
- CI-Workflow, CODEOWNERS, `requirements-dev.txt`.

## 0.3.0

- Saubere Release-Pakete über `tools/release.py` (ohne `__pycache__`).
- Automatische Erkennung alter Firmware (RC-103 4.14, RC-100): Zählrate, Dosis und
  Batterie aus `DATA_BUF`, Temperatur über das `TEMP_degC`-Register.
- Korrekte `GET_VERSION`-Analyse (längenpräfixierte Strings) und teilweise gültige
  SFR-Batch-Antworten.
