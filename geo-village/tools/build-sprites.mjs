// Generates `public/tiles/villagers.png`: 12 distinct 16-bit RPG villager archetypes (rows),
// each with 14 columns of 24x32 px sprites:
//   cols 0..2:  down  (idle, stepA, stepB)
//   cols 3..5:  up    (idle, stepA, stepB)
//   cols 6..8:  right (idle, stepA, stepB)
//   cols 9..11: left  (idle, stepA, stepB)
//   col  12:    down subtle idle-breathe frame (shoulders/chest soft 1px settle)
//   col  13:    down blink frame (eyelids closed)
// Row 12 holds 4 spinning frames of the gold coin.

import fs from "node:fs";
import zlib from "node:zlib";

export const SPRITE_W = 24;
export const SPRITE_H = 32;
export const SPRITE_COLS = 14;

const hex = (s) => [parseInt(s.slice(1, 3), 16), parseInt(s.slice(3, 5), 16), parseInt(s.slice(5, 7), 16), 255];
const shade = ([r, g, b], k) => [
  Math.max(0, Math.min(255, Math.round(r * k))),
  Math.max(0, Math.min(255, Math.round(g * k))),
  Math.max(0, Math.min(255, Math.round(b * k))),
  255,
];
const outlineOf = ([r, g, b]) => [
  Math.max(20, Math.round(r * 0.40 + 14)),
  Math.max(18, Math.round(g * 0.36 + 11)),
  Math.max(24, Math.round(b * 0.42 + 18)),
  255,
];

const SKIN_LIGHT = hex("#fcd6b6");
const SKIN_WARM = hex("#f3bf97");
const SKIN_TAN = hex("#e6ac80");

const ARCHETYPES = [
  // 0: Miller (cs_mill)
  { skin: SKIN_WARM, hair: hex("#6e4730"), tunic: hex("#f0e4ca"), vest: hex("#8c583a"), pants: hex("#54433a"), hat: "cap", hatColor: hex("#9e6b43"), beard: true },
  // 1: Farmer (cs_farm)
  { skin: SKIN_TAN, hair: hex("#7a4b2a"), tunic: hex("#f5ebd2"), overalls: hex("#3d7d47"), pants: hex("#35693d"), hat: "straw", hatColor: hex("#ecc060") },
  // 2: Baker (cs_bakery)
  { skin: SKIN_LIGHT, hair: hex("#8f4d32"), tunic: hex("#c84b44"), apron: hex("#fcfaf5"), pants: hex("#594449"), hat: "chef", hatColor: hex("#ffffff") },
  // 3: Shopkeeper (cs_shop)
  { skin: SKIN_LIGHT, hair: hex("#3d3136"), tunic: hex("#f4ead5"), vest: hex("#2b7a5b"), pants: hex("#423c4a"), goldTrim: true, mustache: true },
  // 4: Olena (cs_olena)
  { skin: SKIN_LIGHT, hair: hex("#753f2b"), tunic: hex("#4f89c6"), skirt: hex("#3e6fa8"), collar: hex("#fff8eb"), longHair: true, ribbon: hex("#d94848") },
  // 5: Petro (cs_petro)
  { skin: SKIN_WARM, hair: hex("#c9934b"), tunic: hex("#3e6cb5"), pants: hex("#4a423b"), belt: hex("#7d4e2d") },
  // 6: Nina (cs_nina)
  { skin: SKIN_LIGHT, hair: hex("#a84632"), tunic: hex("#cc5874"), skirt: hex("#7a445d"), collar: hex("#fbead6"), bobHair: true },
  // 7: Taras (cs_taras)
  { skin: SKIN_TAN, hair: hex("#362b28"), tunic: hex("#d99938"), pants: hex("#3c4b63"), belt: hex("#b83b3b"), mustache: true },
  // 8: Maria (cs_maria)
  { skin: SKIN_LIGHT, hair: hex("#dfb15b"), tunic: hex("#549668"), skirt: hex("#3f7852"), apron: hex("#f7f1df"), longHair: true, ribbon: hex("#f08b49") },
  // 9: Ivan (cs_ivan)
  { skin: SKIN_WARM, hair: hex("#bf5b28"), tunic: hex("#d46a38"), vest: hex("#5c4438"), pants: hex("#433c38"), beard: true },
  // 10: Dmytro (newcomer #1)
  { skin: SKIN_WARM, hair: hex("#2f2933"), tunic: hex("#2f8f8b"), vest: hex("#226868"), pants: hex("#3d3a47"), collar: hex("#e8b84b") },
  // 11: Reserve #2
  { skin: SKIN_LIGHT, hair: hex("#d9a74a"), tunic: hex("#7d5ba6"), pants: hex("#433a52"), hat: "cap", hatColor: hex("#63448a") },
];

function drawCharacterFrame(buf, sheetW, ox, oy, spec, dir, step, opts = {}) {
  const { breathe = false, blink = false } = opts;
  const w = SPRITE_W, h = SPRITE_H;
  const px = Array.from({ length: h }, () => new Array(w).fill(null));
  const group = Array.from({ length: h }, () => new Array(w).fill(null));

  const set = (x, y, col, baseCol = col) => {
    const ix = Math.round(x), iy = Math.round(y);
    if (ix < 1 || ix >= w - 1 || iy < 1 || iy >= h - 1) return;
    px[iy][ix] = col;
    group[iy][ix] = baseCol;
  };
  const rect = (x0, y0, rw, rh, col, baseCol = col) => {
    for (let y = y0; y < y0 + rh; y++) for (let x = x0; x < x0 + rw; x++) set(x, y, col, baseCol);
  };

  const bob = step === 0 ? 0 : -1;
  const bodyBreath = breathe ? 1 : 0; // gentle 1px inhale/settle of head & shoulders
  const legA = step === 1 ? -1 : step === 2 ? 1 : 0;
  const legB = -legA;

  const skin = spec.skin;
  const skinShadow = shade(skin, 0.86);
  const hair = spec.hair;
  const hairHi = shade(hair, 1.24);
  const hairSh = shade(hair, 0.78);
  const tunic = spec.tunic;
  const tunicHi = shade(tunic, 1.16);
  const tunicSh = shade(tunic, 0.82);
  const pants = spec.pants ?? spec.skirt ?? hex("#4a423d");
  const pantsSh = shade(pants, 0.8);
  const boot = hex("#4a3224");
  const bootSh = shade(boot, 0.75);

  const cx = 12;
  const headY = 6 + bob + bodyBreath;
  const bodyY = 16 + bob + bodyBreath;
  const legY = 24 + bob;

  const side = dir === 2 || dir === 3;
  const flip = dir === 3;
  const sx = (dx) => (flip ? cx - 1 - dx : cx + dx);

  // ---- 1. LEGS / SKIRT & BOOTS ----
  if (spec.skirt) {
    const sk = spec.skirt;
    const skSh = shade(sk, 0.82);
    const sway = step === 1 ? -1 : step === 2 ? 1 : 0;
    const skRows = 5 - bodyBreath;
    for (let ry = 0; ry < skRows; ry++) {
      // Flared A-line silhouette instead of a flat box!
      const half = side ? (ry === 0 ? 3 : 4) : ry === 0 ? 4 : ry >= 2 ? 6 : 5;
      for (let dx = -half; dx < half; dx++) {
        const fold = (dx + 6) % 3 === 0 && ry >= 1;
        const c = dx === -half || dx === half - 1 || fold ? skSh : sk;
        set(cx + dx + (ry >= 3 ? sway * 0.4 : 0), legY - 1 + bodyBreath + ry, c, sk);
      }
    }
    if (spec.ribbon) {
      const hem = shade(spec.ribbon, 1.12);
      const half = side ? 4 : 5;
      for (let dx = -half + 1; dx < half - 1; dx += 2) set(cx + dx, legY + 2, hem, sk);
    }
    if (!side) {
      rect(cx - 4, 28 + Math.min(0, legA), 3, 2, boot);
      rect(cx + 1, 28 + Math.min(0, legB), 3, 2, boot);
    } else {
      rect(sx(-3 + legA), 28, 3, 2, boot);
      rect(sx(0 + legB), 28, 3, 2, bootSh, boot);
    }
  } else {
    if (!side) {
      const lLift = step === 1 ? -2 : 0;
      const rLift = step === 2 ? -2 : 0;
      const lH = 4 + (step === 2 ? 1 : 0);
      const rH = 4 + (step === 1 ? 1 : 0);
      rect(cx - 4, legY, 3, lH + lLift, pants);
      rect(cx - 4, legY, 1, lH + lLift, pantsSh, pants);
      rect(cx + 1, legY, 3, rH + rLift, pants);
      rect(cx + 3, legY, 1, rH + rLift, pantsSh, pants);
      rect(cx - 4, legY + lH + lLift, 3, 2, step === 1 ? bootSh : boot, boot);
      rect(cx + 1, legY + rH + rLift, 3, 2, step === 2 ? bootSh : boot, boot);
    } else {
      const backX = step === 0 ? -1 : legB * 2 - 1;
      const frontX = step === 0 ? -1 : legA * 2 - 1;
      rect(sx(backX), legY, 3, 4, pantsSh, pants);
      rect(sx(backX), legY + 4, 4, 2, bootSh, boot);
      rect(sx(frontX), legY, 3, 4, pants);
      rect(sx(frontX), legY + 4, 4, 2, boot);
    }
  }

  // ---- 2. BACK ARM (side view) ----
  if (side) {
    const backSwing = step === 1 ? 2 : step === 2 ? -2 : 0;
    rect(sx(backSwing - 1), bodyY + 1, 3, 5, tunicSh, tunic);
    rect(sx(backSwing - 1), bodyY + 6, 2, 2, skinShadow, skin);
  }

  // ---- 3. TORSO (rounded sloped shoulders!) ----
  const torsoH = 8 - bodyBreath;
  for (let ry = 0; ry < torsoH; ry++) {
    // Taper top row by 1px on each side so shoulders curve naturally instead of a square block
    const torsoHalf = side ? (ry === 0 ? 3 : 4) : ry === 0 ? 4 : 5;
    for (let dx = -torsoHalf; dx < torsoHalf; dx++) {
      const edge = dx === -torsoHalf || dx === torsoHalf - 1;
      const c = ry <= 1 && !edge ? tunicHi : edge || ry >= torsoH - 2 ? tunicSh : tunic;
      set(cx + dx, bodyY + ry, c, tunic);
    }
  }

  if (spec.vest) {
    const v = spec.vest, vSh = shade(v, 0.82);
    if (!side) {
      for (let ry = 1; ry < torsoH - 1; ry++) {
        rect(cx - 5, bodyY + ry, 3, 1, ry > torsoH - 3 ? vSh : v, v);
        rect(cx + 2, bodyY + ry, 3, 1, ry > torsoH - 3 ? vSh : v, v);
      }
      if (spec.goldTrim) {
        for (let ry = 1; ry < torsoH - 2; ry += 2) {
          set(cx - 2, bodyY + ry, hex("#f3c75f"), v);
          set(cx + 1, bodyY + ry, hex("#f3c75f"), v);
        }
      }
    } else {
      rect(cx - 3, bodyY + 1, 6, torsoH - 2, v);
    }
  }

  if (spec.overalls) {
    const ov = spec.overalls, ovHi = shade(ov, 1.12);
    rect(cx - (side ? 3 : 4), bodyY + 3, side ? 6 : 8, torsoH - 3, ov);
    if (!side) {
      rect(cx - 3, bodyY + 1, 2, 3, ov);
      rect(cx + 1, bodyY + 1, 2, 3, ov);
      set(cx - 3, bodyY + 3, hex("#f2c957"), ov);
      set(cx + 2, bodyY + 3, hex("#f2c957"), ov);
      rect(cx - 2, bodyY + 4, 4, 2, ovHi, ov);
    } else {
      rect(sx(-1), bodyY + 1, 2, 3, ov);
    }
  }

  if (spec.apron && dir !== 1) {
    const ap = spec.apron, apSh = shade(ap, 0.88);
    if (!side) {
      rect(cx - 3, bodyY + 2, 6, 8 - bodyBreath, ap);
      rect(cx - 3, bodyY + 9 - bodyBreath, 6, 1, apSh, ap);
      if (spec.hat === "chef") rect(cx - 2, bodyY + 1, 4, 2, ap);
    } else {
      rect(sx(0), bodyY + 2, 4, 8 - bodyBreath, ap);
    }
  }

  if (spec.collar && dir !== 1) {
    const col = spec.collar;
    if (!side) {
      rect(cx - 3, bodyY, 6, 2, col);
      set(cx - 1, bodyY + 2, col);
      set(cx, bodyY + 2, col);
    } else {
      rect(sx(0), bodyY, 3, 2, col);
    }
  }

  if (spec.belt) {
    const by = bodyY + torsoH - 2;
    const bh = side ? 4 : 5;
    rect(cx - bh, by, bh * 2, 2, spec.belt);
    if (!side) rect(cx - 1, by, 2, 2, hex("#e8c15a"), spec.belt);
  }

  // ---- 4. ARMS (curved sleeve cap + hand) ----
  if (!side) {
    const lArmY = bodyY + 1 + (step === 1 ? -1 : step === 2 ? 1 : 0);
    const rArmY = bodyY + 1 + (step === 2 ? -1 : step === 1 ? 1 : 0);
    rect(cx - 6, lArmY, 1, 1, tunic);
    rect(cx - 7, lArmY + 1, 2, 4, tunic);
    rect(cx - 7, lArmY + 5, 2, 2, skin);
    rect(cx + 5, rArmY, 1, 1, tunicSh, tunic);
    rect(cx + 5, rArmY + 1, 2, 4, tunicSh, tunic);
    rect(cx + 5, rArmY + 5, 2, 2, skinShadow, skin);
  } else {
    const frontSwing = step === 1 ? -2 : step === 2 ? 2 : 0;
    rect(sx(frontSwing - 1), bodyY + 1, 3, 5, tunicHi, tunic);
    rect(sx(frontSwing - 1), bodyY + 6, 2, 2, skin);
  }

  // ---- 5. HEAD, HAIR & FACE (rounded cheeks & crown!) ----
  if (spec.longHair && dir !== 0) {
    for (let ry = 2; ry < 11; ry++) {
      const hh = ry === 2 || ry === 10 ? 5 : 6;
      rect(cx - hh, headY + ry, hh * 2, 1, ry <= 4 ? hairHi : ry >= 8 ? hairSh : hair, hair);
    }
  }

  // Rounded oval face silhouette instead of sharp corners
  for (let ry = 1; ry < 10; ry++) {
    const half = ry === 1 ? 3 : ry === 2 || ry === 9 ? 4 : 5;
    for (let dx = -half; dx < half; dx++) {
      const c = ry >= 8 || dx === half - 1 ? skinShadow : skin;
      set(cx + dx, headY + ry, c, skin);
    }
  }

  if (dir === 0) {
    const eye = hex("#26202a");
    const white = hex("#ffffff");
    if (blink) {
      // Peaceful closed eyelids
      rect(cx - 3, headY + 6, 2, 1, shade(skin, 0.62), skin);
      rect(cx + 1, headY + 6, 2, 1, shade(skin, 0.62), skin);
    } else {
      set(cx - 3, headY + 5, white, skin);
      set(cx - 3, headY + 6, eye, skin);
      set(cx - 2, headY + 5, eye, skin);
      set(cx - 2, headY + 6, eye, skin);

      set(cx + 2, headY + 5, white, skin);
      set(cx + 2, headY + 6, eye, skin);
      set(cx + 1, headY + 5, eye, skin);
      set(cx + 1, headY + 6, eye, skin);
    }

    const blush = shade(skin, 0.91);
    blush[0] = Math.min(255, blush[0] + 20);
    set(cx - 4, headY + 7, blush, skin);
    set(cx + 3, headY + 7, blush, skin);

    if (spec.beard) {
      rect(cx - 4, headY + 7, 8, 2, hair);
      rect(cx - 3, headY + 9, 6, 2, hairSh, hair);
      rect(cx - 1, headY + 8, 2, 1, skinShadow, hair);
    } else if (spec.mustache) {
      rect(cx - 3, headY + 7, 6, 1, hair);
    }

    // Rounded hair dome
    rect(cx - 3, headY - 1, 6, 1, hair);
    rect(cx - 5, headY, 10, 3, hair);
    rect(cx - 3, headY + 1, 5, 1, hairHi, hair);
    rect(cx - 6, headY + 2, 2, 4, hair);
    rect(cx + 4, headY + 2, 2, 4, hairSh, hair);
    set(cx - 2, headY + 3, hair);
    set(cx - 1, headY + 3, hair);
    if (spec.longHair) {
      rect(cx - 6, headY + 5, 2, 5, hair);
      rect(cx + 4, headY + 5, 2, 5, hairSh, hair);
      set(cx - 5, headY + 10, hair);
      set(cx + 4, headY + 10, hairSh, hair);
    } else if (spec.bobHair) {
      rect(cx - 6, headY + 5, 2, 3, hair);
      rect(cx + 4, headY + 5, 2, 3, hairSh, hair);
    }
    if (spec.ribbon) {
      rect(cx - 4, headY + 1, 8, 1, spec.ribbon);
      set(cx + 4, headY, shade(spec.ribbon, 1.15), spec.ribbon);
    }
  } else if (dir === 1) {
    for (let ry = -1; ry < 9; ry++) {
      const half = ry === -1 ? 3 : ry === 0 ? 4 : ry >= 7 && !spec.longHair ? 4 : 5;
      for (let dx = -half; dx < half; dx++) {
        const c = ry <= 2 && Math.abs(dx) <= 3 ? hairHi : ry >= 6 ? hairSh : hair;
        set(cx + dx, headY + ry, c, hair);
      }
    }
    if (spec.ribbon) rect(cx - 4, headY + 2, 8, 2, spec.ribbon);
  } else {
    const eye = hex("#26202a");
    set(sx(2), headY + 5, hex("#ffffff"), skin);
    set(sx(3), headY + 5, eye, skin);
    set(sx(3), headY + 6, eye, skin);
    set(sx(5), headY + 6, skin, skin);

    if (spec.beard) rect(sx(1), headY + 7, 4, 3, hair);
    else if (spec.mustache) rect(sx(2), headY + 7, 3, 1, hair);

    for (let dx = -3; dx <= 2; dx++) set(sx(dx), headY - 1, hair);
    for (let dx = -5; dx < 4; dx++) {
      set(sx(dx), headY, hair);
      set(sx(dx), headY + 1, dx >= -2 && dx <= 1 ? hairHi : hair, hair);
      set(sx(dx), headY + 2, hair);
    }
    for (let ry = 2; ry < (spec.longHair ? 10 : spec.bobHair ? 8 : 7); ry++) {
      for (let dx = -5; dx <= -2; dx++) set(sx(dx), headY + ry, ry > 6 ? hairSh : hair, hair);
    }
    if (spec.ribbon) for (let dx = -4; dx <= 3; dx++) set(sx(dx), headY + 2, spec.ribbon);
  }

  // ---- 6. ORGANIC ROUNDED HATS ----
  if (spec.hat === "straw") {
    const hc = spec.hatColor, hHi = shade(hc, 1.14), hSh = shade(hc, 0.8), band = hex("#b84a39");
    rect(cx - 3, headY - 3, 6, 1, hHi, hc);
    rect(cx - 5, headY - 2, 10, 2, hc);
    rect(cx - 5, headY, 10, 1, band, hc);
    rect(cx - 7, headY + 1, 14, 1, hc);
    rect(cx - 8, headY + 2, 16, 1, hSh, hc);
  } else if (spec.hat === "chef") {
    const hc = spec.hatColor, hSh = shade(hc, 0.88);
    rect(cx - 3, headY - 5, 6, 1, hc);
    rect(cx - 5, headY - 4, 10, 3, hc);
    rect(cx - 4, headY - 1, 8, 2, hSh, hc);
    set(cx - 2, headY - 3, hSh, hc);
    set(cx + 1, headY - 3, hSh, hc);
  } else if (spec.hat === "cap") {
    const hc = spec.hatColor, hHi = shade(hc, 1.15), hSh = shade(hc, 0.78);
    rect(cx - 3, headY - 2, 6, 1, hHi, hc);
    rect(cx - 5, headY - 1, 10, 3, hc);
    if (dir === 0) rect(cx - 4, headY + 2, 8, 1, hSh, hc);
    else if (side) for (let dx = -4; dx <= 5; dx++) set(sx(dx), headY + 2, hSh, hc);
  }

  // ---- 7. SOFT 1PX SELVEDGE OUTLINE PASS ----
  const dirs4 = [[0, 1], [0, -1], [-1, 0], [1, 0]];
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const c = px[y][x];
      if (c) {
        const di = ((oy + y) * sheetW + (ox + x)) * 4;
        buf[di] = c[0]; buf[di + 1] = c[1]; buf[di + 2] = c[2]; buf[di + 3] = 255;
        continue;
      }
      let nb = null;
      for (const [dx, dy] of dirs4) {
        const nx = x + dx, ny = y + dy;
        if (nx >= 0 && nx < w && ny >= 0 && ny < h && group[ny][nx]) {
          nb = group[ny][nx];
          break;
        }
      }
      if (nb) {
        const ol = outlineOf(nb);
        const di = ((oy + y) * sheetW + (ox + x)) * 4;
        buf[di] = ol[0]; buf[di + 1] = ol[1]; buf[di + 2] = ol[2]; buf[di + 3] = 235;
      }
    }
  }
}

function drawCoinFrames(buf, sheetW, oy) {
  const widths = [10, 6, 2, 6];
  for (let i = 0; i < 4; i++) {
    const ox = i * SPRITE_W;
    const cw = widths[i];
    const cx = 12, cy = 20;
    for (let dy = -5; dy <= 5; dy++) {
      const maxDx = Math.round((cw / 2) * Math.sqrt(Math.max(0, 1 - (dy / 5.6) ** 2)));
      for (let dx = -maxDx; dx <= maxDx; dx++) {
        const rim = Math.abs(dx) === maxDx || Math.abs(dy) >= 4;
        const shine = dx < 0 && dy < 0 && !rim;
        const col = rim ? [184, 112, 28, 255] : shine ? [255, 246, 178, 255] : [252, 198, 68, 255];
        const di = ((oy + cy + dy) * sheetW + (ox + cx + dx)) * 4;
        buf[di] = col[0]; buf[di + 1] = col[1]; buf[di + 2] = col[2]; buf[di + 3] = 255;
      }
    }
  }
}

const crcTable = new Uint32Array(256);
for (let n = 0; n < 256; n++) {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  crcTable[n] = c >>> 0;
}
function crc32(b) {
  let c = 0xffffffff;
  for (let i = 0; i < b.length; i++) c = crcTable[(c ^ b[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const out = Buffer.alloc(12 + data.length);
  out.writeUInt32BE(data.length, 0);
  out.write(type, 4, 4, "ascii");
  data.copy(out, 8);
  out.writeUInt32BE(crc32(out.subarray(4, 8 + data.length)), 8 + data.length);
  return out;
}
function writePng(path, w, h, rgba) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8; ihdr[9] = 6;
  const raw = Buffer.alloc(h * (1 + w * 4));
  for (let y = 0; y < h; y++) {
    raw[y * (1 + w * 4)] = 0;
    Buffer.from(rgba.buffer, rgba.byteOffset + y * w * 4, w * 4).copy(raw, y * (1 + w * 4) + 1);
  }
  const idat = zlib.deflateSync(raw, { level: 9 });
  fs.writeFileSync(path, Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr), chunk("IDAT", idat), chunk("IEND", Buffer.alloc(0))]));
}

const rows = ARCHETYPES.length + 1;
const sheetW = SPRITE_COLS * SPRITE_W;
const sheetH = rows * SPRITE_H;
const rgba = new Uint8Array(sheetW * sheetH * 4);

ARCHETYPES.forEach((spec, r) => {
  for (let dir = 0; dir < 4; dir++) {
    for (let step = 0; step < 3; step++) {
      const c = dir * 3 + step;
      drawCharacterFrame(rgba, sheetW, c * SPRITE_W, r * SPRITE_H, spec, dir, step);
    }
  }
  drawCharacterFrame(rgba, sheetW, 12 * SPRITE_W, r * SPRITE_H, spec, 0, 0, { breathe: true });
  drawCharacterFrame(rgba, sheetW, 13 * SPRITE_W, r * SPRITE_H, spec, 0, 0, { blink: true });
});
drawCoinFrames(rgba, sheetW, ARCHETYPES.length * SPRITE_H);

const outPath = new URL("../public/tiles/villagers.png", import.meta.url);
writePng(outPath, sheetW, sheetH, rgba);
console.log(`Generated ${outPath.pathname} (${sheetW}x${sheetH})`);
