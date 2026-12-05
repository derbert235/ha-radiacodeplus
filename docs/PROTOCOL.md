# RadiaCode BLE-Protokoll (Reverse-Engineering-Notizen)

Diese Notizen beschreiben das über Bluetooth LE genutzte Protokoll der
RadiaCode-10x-Familie (RC-100/101/102/103/106/110). Quellen: die Python-
Bibliothek `radiacode` (cdump), die macOS-BLE-Transport-Validierung
(Steaeavean/radiacode_stuff) und feldgetestete HA-Integrationen.

## 1. GATT-Profil

| Rolle | UUID |
|---|---|
| Service | `e63215e5-7003-49d8-96b0-b024798fb901` |
| Schreiben (Host → Gerät) | `e63215e6-7003-49d8-96b0-b024798fb901` |
| Notify (Gerät → Host) | `e63215e7-7003-49d8-96b0-b024798fb901` |

Es ist kein Pairing/Passwort nötig.

## 2. Framing

**Request:** `<uint32 total_length><uint16 command><uint8 0><uint8 seq><args…>`
- `seq` = `0x80 + (n % 32)` mit n = laufender Zähler pro Verbindung.
- Der Request wird in Stücken von **max. 18 Bytes** an die Write-Characteristik geschrieben.

**Response:** Kommt als Notify-Fragmente. Das erste Fragment enthält einen
`uint32`-Längenpräfix (Header + Payload). Die Gesamtlänge ist Präfix + Payload.
Der 4-Byte-Request-Header wird im Payload gespiegelt (Echo).

## 3. Session-Initialisierung

1. `SET_EXCHANGE` (0x0007) mit Argumenten `01 FF 12 FF`.
2. `SET_TIME` (0x0A04): `day, month, year-2000, 0, second, minute, hour, 0` (jeweils uint8).
3. `GET_VERSION` (0x000A): Boot- und Target-Firmware-Version. Format (little-endian):
   `uint16 boot_minor, uint16 boot_major, uint8 date_len, date[date_len],
   uint16 target_minor, uint16 target_major, uint8 date_len, date[date_len]`
   (Beispiel RC-103: Target 4.14 → `0E 00 04 00 …`).
4. `GET_SERIAL` (0x000B): Serial-Nummer.
5. `RD_VIRT_STRING` (0x0826) mit VS `CONFIGURATION` (0x0002) → Konfigurationsdatei
   (CP1251); daraus `SpecFormatVersion` (0 oder 1) lesen.

## 4. Befehle

| Kommando | ID | Argumente |
|---|---|---|
| GET_STATUS | 0x0005 | – |
| SET_EXCHANGE | 0x0007 | Magic |
| GET_VERSION | 0x000A | – |
| GET_SERIAL | 0x000B | – |
| RD_VIRT_SFR | 0x0824 | uint32 reg |
| WR_VIRT_SFR | 0x0825 | uint32 reg + value |
| RD_VIRT_STRING | 0x0826 | uint32 vs_id → retcode(=1), uint32 len, data |
| WR_VIRT_STRING | 0x0827 | uint32 vs_id, uint32 len, data |
| RD_VIRT_SFR_BATCH | 0x082A | uint32 count + count×uint32 ids → uint32 validity flags + count×uint32 raw values |
| WR_VIRT_SFR_BATCH | 0x082B | count, ids…, values… |
| SET_TIME | 0x0A04 | 8 Bytes Datum |

**Firmware-Bug (neuere Firmware):** `RD_VIRT_STRING` liefert manchmal ein
Extra-NUL-Byte am Ende; wenn `len(data) == flen + 1` und das letzte Byte `0x00`
ist, abschneiden.

## 5. Messwerte (Firmware ≥ 4.8)

`RD_VIRT_SFR_BATCH` mit:

| Register | ID | Typ | Bedeutung |
|---|---|---|---|
| CPS | 0x8020 | uint32 | Counts/s |
| DR_uR_h | 0x8021 | uint32 | Dosisrate in µR/h (µSv/h = µR/h ÷ 100) |
| DS_uR | 0x8022 | uint32 | Akkumulierte Dosis in µR |
| TEMP_degC | 0x8024 | float32 | Temperatur in °C |
| DR_LEV1_uR_h | 0x8000 | uint32 | Alarmstufe 1 Dosisrate |
| DR_LEV2_uR_h | 0x8001 | uint32 | Alarmstufe 2 Dosisrate |
| CR_LEV1_cp10s | 0x8008 | uint32 | Alarmstufe 1 Zählrate (Counts/10 s) |
| CR_LEV2_cp10s | 0x8009 | uint32 | Alarmstufe 2 Zählrate (Counts/10 s) |
| CR_UNITS | 0x8013 | bool | 0 = cps, 1 = cpm |
| DOSE_RESET | 0x8007 | – | Schreibend: setzt Akkumulation zurück |

Die Raw-Registerwerte sind in little-endian uint32 verpackt; floats werden aus
den 4 Bytes als `f` reinterpretiert.

## 6. Messwerte (ältere Firmware, z. B. RC-103 mit 4.14/4.15 oder RC-100)

Über `RD_VIRT_STRING` VS `DATA_BUF` (0x0100) wird ein Record-Stream gelesen
(verifiziert an einer RC-103, Firmware 4.14, abgeglichen mit dem
Referenz-Decoder von cdump/radiacode):

- Header pro Record: `uint8 seq, uint8 eid, uint8 gid, int32 ts_offset`
  (`ts_offset` in 10-ms-Schritten relativ zur Boot-Zeit). Die Records laufen
  in `seq` fortlaufend; ein Sprung bedeutet ein abgeschnittenes Fenster.
- `gid 0` (eid 0): RealTimeData (15 Bytes) – `float count_rate (cps), float
  dose_rate (R/h), uint16 count_err(×0.1 %), uint16 dose_err(×0.1 %),
  uint16 flags, uint8 rt_flags`
- `eid 1, gid 1/2/3`: Rohe Detektor-Sample-Blöcke: `uint16 samples, uint32 ms`
  gefolgt von `samples × 8/16/14` Bytes – überspringen.
- `gid 1` (eid 0): RawData (8 Bytes) `float cps, float dose_rate (R/h)`
- `gid 2` (eid 0): DoseRateDB (16 Bytes) `uint32 count, float count_rate,
  float dose_rate (R/h), uint16 err, uint16 flags`
- `gid 3`: RareData (14 Bytes) `(duration:I, dose:R:f, temp:H, charge:H, flags:H)` →
  Temperatur `((raw − 2000)/100) °C`, Batterie `(raw/100) %`
- `gid 4`: UserData (16 Bytes) `uint32 count, float count_rate, float
  dose_rate (R/h), uint16 err, uint16 flags`
- `gid 5`: ScheduleData – gleiches Layout wie gid 2/4
- `gid 6`: AccelData `(uint16 x, y, z)`
- `gid 7`: Events `(uint8 event, uint8 param, uint16 flags)`
- `gid 8/9`: RawCountRate / RawDoseRate `(float value, uint16 flags)`

Einheiten umrechnen: 1 R/h = 10⁶ µR/h = 10⁴ µSv/h; 100 µR = 1 µSv.
Firmware 4.14 hat zwar kein CPS/DR/DS-Register, aber `TEMP_degC` (0x8024)
funktioniert bereits – die Integration nutzt das Register, wenn verfügbar.

**Wann liefert das Gerät `RareData`?** Batterie und akkumulierte Dosis existieren
ausschließlich als `gid 3`-Record (verifiziert über die komplette SFR-Liste der
Referenz-Bibliothek `radiacode`/cdump: es gibt keinen Batterie-Register). Auf der
RC-103 (4.15) wurden in einem mitgeschnittenen Fenster (1048 Bytes) nur
`RealTimeData` und zwei Sample-Blöcke (`eid 1, gid 1`) übertragen – die Blöcke
belegen fast das ganze Fenster. `RareData` kommt etwa einmal pro Minute und kann
hinter einer ganzen Minute Raw-Blöcken (~12 KB) liegen.

Die Integration liest daher im „Hunt"-Modus (solange Batterie/akkumulierte Dosis
noch nie gesehen wurden) mit verkürztem Intervall (max. 15 s) und drained den
Buffer über bis zu 16 Fenster (Zeitbudget 15 s), abgebrochen bei
- gefundenem `RareData` (Batterie **und** Akkumulation),
- byte-identischem Fenster (Buffer drained – das Gerät sendet dasselbe Fenster
  noch einmal, statt einer seq-Prüfung, weil eine abgeschnittene Fenster-Kette
  sonst zu früh abbricht),
- Cap oder Zeitbudget.

Die Referenz-Integration (303Bryan/ha-radiacode) liest einmal pro Poll und
cached den Wert über Polls hinweg; die Integration macht dasselbe (Letzter
bekannter Wert bleibt sichtbar) zusätzlich mit dem durchgreifenderen Drain.

## 7. Spektrum

`RD_VIRT_STRING` VS `SPECTRUM` (0x0200):
- Header: `uint32 live_time_seconds, float a0, float a1, float a2` (16 Bytes)
- Format 0: 128 × uint32 Counts
- Format 1: RLE – `uint16 (count << 4 | vlen)` mit vlen 0..5
- Energie: `keV = a0 + a1*channel + a2*channel²`

Zurücksetzen: `WR_VIRT_STRING` mit VS `SPECTRUM`, Länge 0.
