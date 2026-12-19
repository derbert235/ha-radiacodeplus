/* RadiaCodePlus – Lovelace-Karte: Nachbau des RC-10x-LCD-Displays.
 *
 * Installation:
 *   1. Diese Datei nach <HA-Config>/www/radiacode-display-card.js kopieren.
 *   2. Dashboard →bearbeiten →_resources → „JavaScript Modul“ hinzufügen:
 *        /local/radiacode-display-card.js
 *   3. Karte einfügen (Rohkonfiguration):
 *        type: custom:radiacode-display-card
 *        entity: treppe_radiacode_103_rc_103_008574   # optional
 *        title: Treppe                                 # optional
 *        spectrum: true                                # optional (Standard)
 *        ident: true                                   # optional (Standard)
 *
 * Die Karte liest ihre Werte direkt aus hass.states (keine REST-API, kein
 * Token, keine Polling-Schleife) und erkennt die RadiaCode-Entities
 * automatisch – deutsche und englische Entity-Namen werden gleichermaßen
 * unterstützt. Sieht aus wie das Original-LCD: grüne Pixel-Matrix mit
 * Geister-Segmenten, große CPS-Zahl, ±-Unsicherheit, Batterie-Balken,
 * Schlaf-Dimming und Alarm-Blinken; darunter das 128-Kanal-Spektrum mit
 * keV-Achse und die Geräte-Identität.
 *
 * Hinweis: Die LCD-/Spektrum-Zeichnung ist bewusst identisch zu
 * www/radiacode_display.html gehalten (die Seite bleibt die selbstständige
 * Variante für iframe-Bindung und Demo-Modus ohne Home Assistant).
 */

/* =========================================================================
   Reine Logik (auch in Node testbar)
   ========================================================================= */

/* 5x7-Pixel-Font (Zeilen von oben nach unten, '#' = leuchtendes Pixel). */
const FONT = {
  "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
  "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
  "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
  "3": ["#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."],
  "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
  "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
  "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
  "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
  "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
  "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
  "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
  "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
  "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
  "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
  "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
  "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
  "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."],
  "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
  "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
  "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
  "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
  "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
  "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
  "N": ["#...#", "##..#", "#.#..", "#..#.", "#...#", "#...#", "#...#"],
  "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
  "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
  "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
  "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
  "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
  "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
  "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
  "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
  "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
  "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
  "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
  "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
  " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
  ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
  ",": [".....", ".....", ".....", ".....", ".##..", ".##..", ".#..."],
  "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
  ":": [".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."],
  "/": ["....#", "...#.", "...#.", "..#..", ".#...", ".#...", "#...."],
  "%": ["##..#", "##.#.", "...#.", "..#..", ".#...", ".#.##", "#..##"],
  "°": [".##..", "#..#.", "#..#.", ".##..", ".....", ".....", "....."],
  "±": ["..#..", "..#..", "#####", "..#..", "..#..", ".....", "#####"],
  "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
  /* µ als Symbol mit Unterlängen-Strich; "Μ" ist das griechische Mu,
     zu dem String.toUpperCase() das lateinische µ macht – beides gemappt. */
  "µ": [".....", ".....", "#...#", "#...#", "#...#", ".####", "#...."],
  "Μ": [".....", ".....", "#...#", "#...#", "#...#", ".####", "#...."],
};

/* Kleine Icon-Bitmaps (8x8), '#' = Pixel an. */
const ICONS = {
  speaker_on: [
    "....#..#",
    "...##.#.",
    "..###.#.",
    "####..#.",
    "####..#.",
    "..###.#.",
    "...##.#.",
    "....#..#",
  ],
  speaker_off: [
    "...#....",
    "..##....",
    ".###..#.",
    "####.#..",
    "####.#..",
    ".###..#.",
    "..##....",
    "...#....",
  ],
  signal: [
    "........",
    "......##",
    "......##",
    "...##.##",
    "...##.##",
    "##.##.##",
    "##.##.##",
    "##.##.##",
  ],
  lock: [
    "..####..",
    ".#....#.",
    ".#....#.",
    "########",
    "########",
    "###..###",
    "###..###",
    "########",
  ],
};

/* Rollen → mögliche Entity-Suffixe (deutsch zuerst, englischer Fallback). */
const ROLES = {
  cps: ["_zahlrate", "_count_rate", "_cps"],
  dose: ["_dosisrate", "_dose_rate"],
  acc: ["_akkumulierte_dosis", "_accumulated_dose"],
  batt: ["_batterie", "_battery"],
  temp: ["_geratetemperatur", "_geraetetemperatur", "_device_temperature", "_temperatur"],
  spec: ["_spektrum_gesamtkennzahlen", "_spectrum_total_counts", "_spektrum"],
  alarm1: ["_alarm_stufe_1", "_alarm_level_1"],
  alarm2: ["_alarm_stufe_2", "_alarm_level_2"],
};

/** Zahl aus einem HA-State ziehen; unknown/unavailable → null. */
export function num(v) {
  if (v === null || v === undefined) return null;
  const s = String(v).toLowerCase();
  if (s === "unknown" || s === "unavailable" || s === "none" || s === "") return null;
  const n = parseFloat(s);
  return Number.isFinite(n) ? n : null;
}

/** Prefix (inkl. Domäne, z. B. "sensor.treppe_...") eines Geräts finden. */
export function findPrefix(states) {
  const counts = new Map();
  for (const s of states) {
    for (const role of Object.keys(ROLES)) {
      for (const suf of ROLES[role]) {
        if (s.entity_id.endsWith(suf)) {
          const p = s.entity_id.slice(0, -suf.length);
          counts.set(p, (counts.get(p) || 0) + 1);
        }
      }
    }
  }
  let best = null, bestN = 0;
  for (const [p, n] of counts) if (n > bestN) { best = p; bestN = n; }
  return best;
}

/** Zu einer Rolle gehörige Entity aus einer State-Liste wählen. */
export function roleEntity(states, role) {
  for (const suf of ROLES[role]) {
    const hit = states.find((s) => s.entity_id.endsWith(suf));
    if (hit) return hit;
  }
  return null;
}

/** Aus HA-States (Array) das Anzeige-Datenmodell bauen. */
export function buildData(states) {
  const cpsS = roleEntity(states, "cps");
  const doseS = roleEntity(states, "dose");
  const accS = roleEntity(states, "acc");
  const battS = roleEntity(states, "batt");
  const tempS = roleEntity(states, "temp");
  const specS = roleEntity(states, "spec");
  const a1S = roleEntity(states, "alarm1");
  const a2S = roleEntity(states, "alarm2");

  const cps = num(cpsS && cpsS.state);
  const dose = num(doseS && doseS.state);
  if (cps === null && dose === null && !specS) return null;

  let spectrum = null;
  if (specS) {
    const counts = Array.isArray(specS.attributes.counts)
      ? specS.attributes.counts.map(num).filter((v) => v !== null && v >= 0)
      : [];
    let total = num(specS.state);
    if (total === null && counts.length) total = counts.reduce((a, b) => a + b, 0);
    spectrum = {
      counts,
      total,
      peakChannel: specS.attributes.peak_channel ?? null,
      peakKeV: specS.attributes.peak_energy_keV ?? null,
      live: specS.attributes.live_time_seconds ?? null,
      cal: Array.isArray(specS.attributes.energy_calibration) ? specS.attributes.energy_calibration : null,
    };
  }

  const attr = (name) => {
    for (const s of states) if (s.attributes && s.attributes[name] !== undefined) return s.attributes[name];
    return null;
  };
  let online = null;
  for (const s of states) {
    if (s.attributes && s.attributes.device_online !== undefined) { online = !!s.attributes.device_online; break; }
  }

  return {
    cps,
    dose,
    doseUnit: (doseS && doseS.attributes.unit_of_measurement) || "µSv/h",
    acc: num(accS && accS.state),
    accUnit: (accS && accS.attributes.unit_of_measurement) || "µSv",
    batt: num(battS && battS.state),
    temp: num(tempS && tempS.state),
    online, // true/false/null (unbekannt)
    alarm1: a1S ? a1S.state === "on" : null,
    alarm2: a2S ? a2S.state === "on" : null,
    spectrum,
    ident: {
      name: attr("device_name"),
      model: attr("model"),
      firmware: attr("firmware"),
      serial: attr("serial_number"),
      bt: attr("bluetooth_address"),
    },
  };
}

/* =========================================================================
   LCD- und Spektrum-Zeichnung (identisch zur HTML-Seite)
   ========================================================================= */

const LCD_W = 208, LCD_H = 78; // Logikgröße in LCD-Pixeln
const ON = "#26331e";           // leuchtendes Pixel (dunkel auf grün)
const BG = "#9db868";
const GHOST = "rgba(38,51,30,0.13)"; // inaktive Pixel (Geister-Segmente)

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function drawGlyph(ctx, glyph, x, y, s, color) {
  ctx.fillStyle = color;
  for (let r = 0; r < 7; r++) {
    const row = glyph[r];
    let c = 0;
    while (c < 5) {
      if (row[c] === "#") {
        let c2 = c;
        while (c2 < 5 && row[c2] === "#") c2++;
        ctx.fillRect(x + c * s, y + r * s, (c2 - c) * s, s);
        c = c2;
      } else c++;
    }
  }
}

function drawText(ctx, text, x, y, s, color) {
  text = String(text).toUpperCase();
  let cx = x;
  for (const ch of text) {
    drawGlyph(ctx, FONT[ch] || FONT[" "], cx, y, s, color);
    cx += 6 * s;
  }
}

function textWidth(text, s) {
  return String(text).length * 6 * s - 2 * s;
}

function drawIcon(ctx, icon, x, y, s, color) {
  ctx.fillStyle = color;
  for (let r = 0; r < icon.length; r++) {
    for (let c = 0; c < icon[r].length; c++) {
      if (icon[r][c] === "#") ctx.fillRect(x + c * s, y + r * s, s, s);
    }
  }
}

function fmtBig(v) {
  if (v === null) return "-----";
  if (v >= 9999) return "9999+";
  if (v >= 100) return String(Math.round(v));
  return v.toFixed(1);
}

export function fmtUnc(total) {
  if (!total || total <= 0) return null;
  const u = 100 / Math.sqrt(total);
  return (u >= 10 ? u.toFixed(0) : u >= 1 ? u.toFixed(1) : u.toFixed(2)) + "%";
}

/**
 * LCD auf ein Canvas zeichnen. data = Datenmodell (oder null),
 * missing = true, wenn keine RadiaCode-Entities gefunden wurden.
 */
export function drawLCD(canvas, data, missing) {
  const parent = canvas.parentElement;
  const dpr = (typeof window !== "undefined" && window.devicePixelRatio) || 1;
  const cssW = parent ? parent.clientWidth - 28 : 600; // Bezel-Padding
  if (cssW <= 0) return;
  const u = Math.max(1, Math.floor((cssW * dpr) / LCD_W));
  canvas.width = LCD_W * u;
  canvas.height = LCD_H * u;
  canvas.style.height = canvas.height / dpr + "px";
  const ctx = canvas.getContext("2d");
  ctx.imageSmoothingEnabled = false;

  ctx.fillStyle = BG;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  const R = (x, y, w, h, color) => {
    ctx.fillStyle = color;
    ctx.fillRect(Math.round(x * u), Math.round(y * u), Math.round(w * u), Math.round(h * u));
  };
  const T = (txt, x, y, s, color) => drawText(ctx, txt, x * u, y * u, s * u, color || ON);
  const TW = (txt, s) => textWidth(txt, s); // Breite in LCD-Einheiten

  if (!data) {
    const txt = missing ? "KEIN GERAET GEFUNDEN" : "LADE";
    const s = missing ? 2 : 2;
    T(txt, (LCD_W - textWidth(txt, s)) / 2, missing ? 32 : 32, s);
    if (missing) T("ENTITY PRUEFEN", (LCD_W - textWidth("ENTITY PRUEFEN", 1)) / 2, 52, 1);
    return;
  }

  const sleeping = data.online === false;
  const blink = (Date.now() % 1000) < 500;

  /* Kopfzeile: Uhrzeit, Temperatur, Icons, Batterie */
  const now = new Date();
  T(String(now.getHours()).padStart(2, "0") + ":" + String(now.getMinutes()).padStart(2, "0"), 5, 4, 1);
  if (data.temp !== null) T(Math.round(data.temp) + "°C", 42, 4, 1);

  const battTxt = data.batt !== null ? Math.round(data.batt) + "%" : "";
  const battTxtW = battTxt ? TW(battTxt, 1) + 3 : 0;
  let ix = LCD_W - 5 - battTxtW - 11; // Batterie-Icon
  const iconY = 3;
  R(ix, iconY, 10, 8, ON); // Rahmen
  R(ix + 1, iconY + 1, 8, 6, BG);
  R(ix + 10, iconY + 3, 1, 2, ON); // Pluspol
  if (data.batt !== null) {
    const fill = Math.round(clamp(data.batt, 0, 100) / 100 * 8);
    if (fill > 0) R(ix + 1, iconY + 1, fill, 6, ON);
  }
  if (battTxt) T(battTxt, ix + 14, iconY + 1, 1);
  ix -= 12;
  drawIcon(ctx, ICONS.lock, ix * u, iconY * u, u, ON); // Schloss (Deko wie am Gerät)
  ix -= 12;
  if (sleeping) T("ZZ", ix, iconY + 1, 1); // Gerät schläft
  else drawIcon(ctx, ICONS.signal, ix * u, iconY * u, u, ON);
  ix -= 12;
  drawIcon(ctx, data.alarm1 && blink ? ICONS.speaker_on : ICONS.speaker_off, ix * u, iconY * u, u, ON);

  /* Große Zählrate (CPS) als 5x7-Matrix, Scale 4 */
  const S = 4, bigY = 17, bigX = 6;
  const big = fmtBig(data.cps);
  for (let i = 0; i < big.length; i++) {
    for (let r = 0; r < 7; r++) {
      for (let c = 0; c < 5; c++) R(bigX + (i * 6 + c) * S, bigY + r * S, S, S, GHOST);
    }
  }
  drawText(ctx, big, bigX * u, bigY * u, S * u, ON);
  const bigEnd = bigX + big.length * 6 * S;

  const midX = Math.min(bigEnd + 6, LCD_W - 56);
  T("CPS", midX, bigY + 1, 2);
  const unc = data.spectrum ? fmtUnc(data.spectrum.total) : null;
  if (unc) T("±" + unc, midX, bigY + 20, 1);
  if (data.alarm2) T("ALARM 2", midX, bigY + 28, 1, blink ? ON : GHOST);

  /* Batterie-Balken rechts (5 Segmente) */
  const barX = LCD_W - 20, barY = bigY, cell = 5, gap = 1;
  const filled = data.batt !== null ? Math.round(clamp(data.batt, 0, 100) / 20) : 0;
  for (let r = 0; r < 5; r++) {
    const y = barY + (4 - r) * (cell + gap);
    R(barX, y, cell + 2, cell, GHOST);
    if (r < filled) R(barX, y, cell + 2, cell, ON);
  }

  /* Fußzeile: Dosisrate + akkumulierte Dosis */
  T("DOSIS " + (data.dose !== null ? data.dose.toFixed(3) : "-") + " " + data.doseUnit, 5, 62, 1);
  if (data.acc !== null) {
    const accTxt = "AKK " + data.acc.toFixed(2) + " " + data.accUnit;
    T(accTxt, LCD_W - 5 - TW(accTxt, 1), 62, 1);
  }

  if (sleeping) R(0, 0, LCD_W, LCD_H, "rgba(157,184,104,0.38)"); // Schlaf-Dimming
}

function niceStep(raw) {
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const m = raw / p;
  return (m >= 5 ? 5 : m >= 2 ? 2 : 1) * p;
}

/** Spektrum (128 Kanäle) als Balkendiagramm mit keV-Achse zeichnen. */
export function drawSpectrum(canvas, data, mutedColor) {
  const dpr = (typeof window !== "undefined" && window.devicePixelRatio) || 1;
  const cssW = canvas.clientWidth || 880;
  const cssH = 170;
  canvas.width = cssW * dpr;
  canvas.height = cssH * dpr;
  canvas.style.height = cssH + "px";
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, cssW, cssH);
  const muted = mutedColor || "#888";

  const spec = data && data.spectrum;
  if (!spec || !spec.counts || !spec.counts.length) {
    ctx.fillStyle = muted;
    ctx.font = "12px ui-monospace, Menlo, monospace";
    ctx.textAlign = "center";
    ctx.fillText("Noch kein Spektrum empfangen – Gerät schläft oder ist inaktiv.", cssW / 2, cssH / 2);
    return "";
  }

  const counts = spec.counts, n = counts.length;
  let max = 1;
  for (const c of counts) if (c > max) max = c;

  const mL = 8, mR = 8, mT = 14, mB = 24;
  const cw = cssW - mL - mR, chH = cssH - mT - mB;
  const barW = Math.max(1, Math.floor(cw / n) - 1);

  const stops = [[47, 107, 60], [111, 174, 78], [232, 197, 71], [224, 122, 47], [214, 69, 69]];
  const ramp = (t) => {
    t = clamp(t, 0, 1) * (stops.length - 1);
    const i = Math.min(stops.length - 2, Math.floor(t));
    const f = t - i;
    const a = stops[i], b = stops[i + 1];
    return "rgb(" + a.map((v, k) => Math.round(v + (b[k] - v) * f)).join(",") + ")";
  };

  ctx.fillStyle = "rgba(128,128,128,0.25)";
  ctx.fillRect(mL, mT + chH, cw, 1);
  for (let i = 0; i < n; i++) {
    const c = counts[i];
    if (c <= 0) continue;
    const h = Math.sqrt(c / max) * chH; // √-Skala wie auf dem Gerät
    ctx.fillStyle = ramp(c / max);
    ctx.fillRect(mL + Math.round(i * cw / n), mT + chH - h, barW, h);
  }

  if (spec.peakChannel !== null && spec.peakChannel >= 0 && spec.peakChannel < n) {
    const px = mL + Math.round(spec.peakChannel * cw / n) + barW / 2;
    ctx.strokeStyle = "rgba(255,255,255,0.75)";
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(px, mT);
    ctx.lineTo(px, mT + chH);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#fff";
    ctx.font = "11px ui-monospace, Menlo, monospace";
    ctx.textAlign = px > cssW - 90 ? "right" : "left";
    ctx.fillText(spec.peakKeV !== null ? spec.peakKeV + " keV" : "Peak", px + (px > cssW - 90 ? -4 : 4), mT + 10);
  }

  const cal = spec.cal && spec.cal.length === 3 ? spec.cal : [0, 23.5, 0];
  const energy = (ch) => cal[0] + cal[1] * ch + cal[2] * ch * ch;
  const eMax = energy(n - 1);
  const step = niceStep(eMax / 5);
  ctx.fillStyle = muted;
  ctx.strokeStyle = "rgba(128,128,128,0.4)";
  ctx.font = "10px ui-monospace, Menlo, monospace";
  ctx.textAlign = "center";
  for (let e = step; e <= eMax; e += step) {
    let bestCh = 0, bestD = Infinity;
    for (let ch = 0; ch < n; ch++) {
      const dd = Math.abs(energy(ch) - e);
      if (dd < bestD) { bestD = dd; bestCh = ch; }
    }
    const x = mL + Math.round(bestCh * cw / n) + barW / 2;
    ctx.beginPath();
    ctx.moveTo(x, mT + chH + 1);
    ctx.lineTo(x, mT + chH + 5);
    ctx.stroke();
    ctx.fillText(String(Math.round(e)), x, mT + chH + 16);
  }
  ctx.textAlign = "right";
  ctx.fillText("keV", cssW - mR, mT + chH + 16);

  const parts = [];
  if (spec.total !== null) parts.push("Σ " + spec.total + " Counts");
  if (spec.live !== null) parts.push("Live " + spec.live + " s");
  if (spec.peakChannel !== null) {
    parts.push("Peak K" + spec.peakChannel + (spec.peakKeV !== null ? " · " + spec.peakKeV + " keV" : ""));
  }
  return parts.join(" · ");
}

/* =========================================================================
   Lovelace-Element
   ========================================================================= */

if (typeof customElements !== "undefined" && !customElements.get("radiacode-display-card")) {
  const STYLE = `
    :host { display: block; }
    .bezel {
      background: #23272d; border-radius: 18px; padding: 14px;
      box-shadow: 0 8px 28px rgba(0,0,0,.35), inset 0 1px 0 rgba(255,255,255,.07);
    }
    canvas { width: 100%; display: block; }
    #lcd { border-radius: 6px; background: ${BG}; box-shadow: inset 0 0 14px rgba(0,0,0,.30); }
    .label {
      margin-top: 8px; text-align: center; color: var(--secondary-text-color, #98a2ad);
      font-size: 11px; letter-spacing: .14em; text-transform: uppercase;
      font-family: var(--paper-font-body2_font_family, system-ui), sans-serif;
    }
    .panel {
      margin-top: 14px; background: var(--card-background-color, #1d222a);
      border: 1px solid var(--divider-color, #2c333d); border-radius: 12px; padding: 12px 14px;
    }
    .panel > header {
      display: flex; justify-content: space-between; align-items: baseline; gap: 10px;
      margin-bottom: 8px; flex-wrap: wrap;
    }
    h2 {
      margin: 0; font-size: 12px; font-weight: 600; letter-spacing: .1em;
      text-transform: uppercase; color: var(--secondary-text-color, #98a2ad);
    }
    .info {
      font-size: 12px; color: var(--secondary-text-color, #98a2ad);
      font-family: var(--code-font-family, ui-monospace, Menlo, monospace);
    }
    dl { margin: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 3px 18px; }
    .row { display: flex; gap: 8px; font-size: 13px; color: var(--primary-text-color, #e8eaed); }
    dt { color: var(--secondary-text-color, #98a2ad); min-width: 86px; }
    dd { margin: 0; font-family: var(--code-font-family, ui-monospace, Menlo, monospace); }
    .hidden { display: none; }
  `;

  class RadiacodeDisplayCard extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this.shadowRoot.innerHTML = `
        <style>${STYLE}</style>
        <div class="bezel"><canvas id="lcd"></canvas></div>
        <div class="label" id="label">RadiaCode · Original-Display-Nachbau</div>
        <section class="panel" id="spec-panel">
          <header><h2>Spektrum (128 Kanäle)</h2><span class="info" id="spec-info">–</span></header>
          <canvas id="spec"></canvas>
        </section>
        <section class="panel" id="ident-panel"><header><h2>Gerät</h2></header><dl id="ident"></dl></section>
      `;
      this._data = null;
      this._missing = false;
      this._timer = setInterval(() => this._render(), 1000); // Uhr + Blink-Icons
    }

    setConfig(config) {
      this._config = Object.assign(
        { entity: "", title: "", spectrum: true, ident: true },
        config || {}
      );
      this.shadowRoot.getElementById("spec-panel").classList.toggle("hidden", !this._config.spectrum);
      this.shadowRoot.getElementById("ident-panel").classList.toggle("hidden", !this._config.ident);
      if (this._config.title) {
        this.shadowRoot.getElementById("label").textContent = this._config.title;
      }
      this._render();
    }

    set hass(hass) {
      this._hass = hass;
      this._updateFromHass();
      this._render();
    }

    get hass() {
      return this._hass;
    }

    _updateFromHass() {
      if (!this._hass || !this._hass.states) return;
      const states = Object.entries(this._hass.states).map(([entity_id, s]) => ({
        entity_id,
        state: s.state,
        attributes: s.attributes || {},
      }));
      const rc = states.filter((s) => /radiacode/i.test(s.entity_id));
      if (!rc.length) { this._data = null; this._missing = true; return; }
      this._missing = false;
      let prefix = (this._config && this._config.entity) || findPrefix(rc);
      const bare = String(prefix).replace(/^(sensor|binary_sensor)\./, "");
      const mine = rc.filter((s) => s.entity_id.includes(bare));
      this._data = buildData(mine);
    }

    _render() {
      if (!this.shadowRoot || !this._config) return;
      drawLCD(this.shadowRoot.getElementById("lcd"), this._data, this._missing);
      const info = this.shadowRoot.getElementById("spec-info");
      if (this._config.spectrum) {
        const muted = getComputedStyle(document.documentElement)
          .getPropertyValue("--secondary-text-color").trim();
        info.textContent = drawSpectrum(this.shadowRoot.getElementById("spec"), this._data, muted) || "–";
      }
      if (this._config.ident) {
        const i = (this._data && this._data.ident) || {};
        const d = this._data;
        const rows = [
          ["Name", i.name],
          ["Modell", i.model],
          ["Firmware", i.firmware],
          ["Serien-Nr.", i.serial],
          ["Bluetooth", i.bt],
          ["Verbindung", d ? (d.online === false ? "schläft (letzte Werte sichtbar)" : d.online === true ? "online" : "unbekannt") : "–"],
          ["Alarm 1 / 2", d && d.alarm1 !== null ? ((d.alarm1 ? "AN" : "aus") + " / " + (d.alarm2 ? "AN" : "aus")) : "–"],
          ["Akkumulierte Dosis", d && d.acc !== null ? d.acc.toFixed(3) + " " + d.accUnit : "–"],
        ];
        this.shadowRoot.getElementById("ident").innerHTML = rows
          .map(([k, v]) => `<div class="row"><dt>${k}</dt><dd>${v === null || v === undefined || v === "" ? "—" : v}</dd></div>`)
          .join("");
      }
    }

    disconnectedCallback() {
      clearInterval(this._timer);
    }

    getCardSize() {
      if (this._config && this._config.spectrum) return 9;
      return 5;
    }

    static getConfigElement() {
      return undefined; // reine YAML-Karte (bewusst schlank gehalten)
    }

    static getStubConfig() {
      return { title: "RadiaCode" };
    }
  }

  customElements.define("radiacode-display-card", RadiacodeDisplayCard);

  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "radiacode-display-card",
    name: "RadiaCode Display",
    description: "LCD-Nachbau des RC-10x mit Spektrum und Geräte-Info (RadiaCodePlus)",
    preview: true,
  });
}
