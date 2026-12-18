/* BookPilot's background painting: an original, procedurally painted Romantic landscape
   (misty mountain valley, firs, a forested slope, a rocky foreground), finished with
   thousands of small brush dabs and an aged-canvas texture.
   It is painted once on a <canvas> in the browser (about a fifth of a second), then kept in
   localStorage, so later visits show it instantly. No image files, no third-party artwork. */

const VERSION = "landscape-v5";

function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A jagged ridge line by midpoint displacement: y values for x = 0..w (inclusive), step 1. */
function ridge(w: number, left: number, right: number, rough: number, r: () => number, peaks: [number, number, number][] = []) {
  let n = 1;
  while (n < w) n *= 2;
  const ys = new Array(n + 1).fill(0);
  ys[0] = left;
  ys[n] = right;
  let step = n, amp = rough;
  while (step > 1) {
    const half = step / 2;
    for (let i = half; i < n; i += step) ys[i] = (ys[i - half] + ys[i + half]) / 2 + (r() - 0.5) * amp;
    step = half;
    amp *= 0.55;
  }
  const out: number[] = [];
  for (let x = 0; x <= w; x++) {
    let y = ys[Math.round((x / w) * n)];
    for (const [px, ph, pw] of peaks) y -= ph * Math.max(0, 1 - Math.abs(x - px) / pw) ** 1.6;
    out.push(y);
  }
  return out;
}

function fillRidge(ctx: CanvasRenderingContext2D, ys: number[], h: number, top: string, bottom: string, y0: number, y1: number) {
  const g = ctx.createLinearGradient(0, y0, 0, y1);
  g.addColorStop(0, top);
  g.addColorStop(1, bottom);
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.moveTo(0, h);
  ys.forEach((y, x) => ctx.lineTo(x, y));
  ctx.lineTo(ys.length - 1, h);
  ctx.closePath();
  ctx.fill();
}

/** A fir tree: a trunk and tiers of short drooping branch strokes. */
function fir(ctx: CanvasRenderingContext2D, x: number, base: number, h: number, color: string, r: () => number, light = "#7d8a68") {
  ctx.strokeStyle = color;
  ctx.lineCap = "round";
  ctx.lineWidth = Math.max(1, h * 0.018);
  ctx.beginPath();
  ctx.moveTo(x, base);
  ctx.lineTo(x, base - h);
  ctx.stroke();
  const tiers = Math.max(6, Math.round(h / 7));
  for (let i = 0; i < tiers; i++) {
    const t = i / tiers;
    const y = base - h * 0.08 - (h * 0.92) * t;
    const half = h * 0.24 * (1 - t) ** 1.1 * (0.75 + r() * 0.5);
    const twigs = 3 + Math.round(half / 3);
    for (let k = 0; k < twigs; k++) {
      const side = k % 2 ? 1 : -1;
      const len = half * (0.55 + r() * 0.45);
      ctx.lineWidth = Math.max(0.8, h * (0.012 + r() * 0.012));
      ctx.beginPath();
      ctx.moveTo(x + side * r() * 2, y + (r() - 0.5) * 3);
      ctx.quadraticCurveTo(x + side * len * 0.6, y + len * 0.12, x + side * len, y + len * (0.28 + r() * 0.2));
      ctx.stroke();
    }
    // light falls from the upper right: a few paler twigs on that side
    if (r() < 0.75) {
      ctx.save();
      ctx.strokeStyle = light;
      ctx.globalAlpha = 0.55;
      const len = half * (0.4 + r() * 0.4);
      ctx.beginPath();
      ctx.moveTo(x + 1, y - 1);
      ctx.quadraticCurveTo(x + len * 0.6, y + len * 0.08, x + len, y + len * 0.3);
      ctx.stroke();
      ctx.restore();
      ctx.strokeStyle = color;
    }
  }
}

/** Sunlit and shadowed faces: strokes that run down each slope from the ridge line. */
function shadeSlopes(ctx: CanvasRenderingContext2D, ys: number[], floor: number, r: () => number) {
  for (let x = 2; x < ys.length - 8; x += 4) {
    const dy = ys[x + 6] - ys[x];
    const lit = dy < 0;
    const depth = (floor - ys[x]) * (0.25 + r() * 0.6);
    if (depth <= 4) continue;
    ctx.strokeStyle = lit ? `rgba(255,238,226,${0.05 + r() * 0.1})` : `rgba(60,55,80,${0.03 + r() * 0.08})`;
    ctx.lineWidth = 1 + r() * 2.5;
    const lean = Math.max(-1.2, Math.min(1.2, dy / 6));
    ctx.beginPath();
    ctx.moveTo(x, ys[x] + 2);
    ctx.lineTo(x + lean * depth * 0.6 + (r() - 0.5) * 6, ys[x] + depth);
    ctx.stroke();
  }
}

function painting(w: number, h: number): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const ctx = c.getContext("2d")!;
  const r = rng(1913);

  // 1. Sky: pale lavender-grey above, warm rosy haze toward the peaks.
  const sky = ctx.createLinearGradient(0, 0, 0, h * 0.55);
  sky.addColorStop(0, "#c9c3cd");
  sky.addColorStop(0.45, "#ddd2d0");
  sky.addColorStop(1, "#ead9cc");
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, w, h);
  const glow = ctx.createRadialGradient(w * 0.62, h * 0.12, 0, w * 0.62, h * 0.12, w * 0.45);
  glow.addColorStop(0, "rgba(255,236,214,0.75)");
  glow.addColorStop(1, "rgba(255,236,214,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, w, h);

  // 2. Mountain ranges, far to near, each fading into valley mist.
  const ranges: [number, number, string, string, [number, number, number][]][] = [
    [0.26, 120, "#b7b1c3", "#d8cdcd", [[w * 0.22, h * 0.12, w * 0.18], [w * 0.7, h * 0.08, w * 0.2]]],
    [0.34, 140, "#a19dae", "#cfc4c6", [[w * 0.12, h * 0.14, w * 0.2], [w * 0.55, h * 0.06, w * 0.15]]],
    [0.42, 120, "#8e8c9b", "#c9bfc0", [[w * 0.33, h * 0.1, w * 0.22], [w * 0.88, h * 0.12, w * 0.2]]],
    [0.52, 90, "#7a7c86", "#bdb4b0", [[w * 0.05, h * 0.12, w * 0.25]]],
  ];
  for (const [base, rough, top, bottom, peaks] of ranges) {
    const ys = ridge(w, h * base + (r() - 0.5) * 40, h * base + (r() - 0.5) * 40, rough, r, peaks);
    fillRidge(ctx, ys, h, top, bottom, Math.min(...ys), h * (base + 0.2));
    shadeSlopes(ctx, ys, h * (base + 0.16), r);
    const mist = ctx.createLinearGradient(0, h * (base + 0.02), 0, h * (base + 0.16));
    mist.addColorStop(0, "rgba(236,226,220,0)");
    mist.addColorStop(1, "rgba(236,226,220,0.55)");
    ctx.fillStyle = mist;
    ctx.fillRect(0, h * base, w, h * 0.2);
  }

  // 3. The valley floor in mist, then the forested hillside rising on the right.
  const valley = ctx.createLinearGradient(0, h * 0.62, 0, h * 0.9);
  valley.addColorStop(0, "rgba(196,196,186,0.0)");
  valley.addColorStop(0.4, "rgba(170,176,160,0.55)");
  valley.addColorStop(1, "rgba(130,140,115,0.8)");
  ctx.fillStyle = valley;
  ctx.fillRect(0, h * 0.62, w, h * 0.3);
  const hillNoise = ridge(w, 0, 0, 70, r);
  const slope = hillNoise.map((n, x) => {
    const t = Math.max(0, (x - w * 0.48) / (w * 0.52));
    const rise = 1 - (1 - Math.min(1, t)) ** 2.2;
    return h * 0.86 - h * 0.56 * rise + n * (0.3 + t);
  });
  fillRidge(ctx, slope, h, "#6f7a63", "#4a5543", h * 0.3, h);
  const forest = ["#26301f", "#1f2a1d", "#34402e", "#2c3826", "#463d30", "#4d3833", "#33442f"];
  for (let i = 0; i < 1500; i++) {
    const x = w * 0.46 + r() * w * 0.56;
    const top = slope[Math.min(w, Math.max(0, Math.round(x)))];
    if (top > h * 0.95) continue;
    const base = top + Math.pow(r(), 0.7) * (h - top) * 0.9;
    const scale = 0.6 + (base / h) * 0.9;
    fir(ctx, x, base, (18 + r() * 40) * scale, forest[Math.floor(r() * forest.length)], r, r() < 0.5 ? "#8e9a74" : "#a8936c");
  }
  // a few autumn crowns and rose rocks among the trees, as in old valley paintings
  for (let i = 0; i < 160; i++) {
    const x = w * 0.5 + r() * w * 0.5;
    const top = slope[Math.round(x)];
    const y = top + r() * (h - top);
    ctx.fillStyle = ["#9b6b5c", "#b0866a", "#8a5f62", "#a59070"][Math.floor(r() * 4)];
    ctx.globalAlpha = 0.45;
    ctx.beginPath();
    ctx.ellipse(x, y, 3 + r() * 7, 2 + r() * 5, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;

  // 4. Rocky foreground with heather: rose, ochre, violet.
  const fg = ridge(w, h * 0.86, h * 0.9, 50, r, [[w * 0.38, h * 0.06, w * 0.18]]);
  fillRidge(ctx, fg, h, "#8c7468", "#6b5a52", h * 0.78, h);
  const heather = ["#b4838f", "#c49a77", "#9a7f9e", "#a3865f", "#c7a495", "#7f8a68"];
  for (let i = 0; i < 2600; i++) {
    const x = r() * w;
    const y = fg[Math.round(x)] + r() * (h - fg[Math.round(x)]);
    ctx.fillStyle = heather[Math.floor(r() * heather.length)];
    ctx.globalAlpha = 0.35 + r() * 0.4;
    ctx.beginPath();
    ctx.ellipse(x, y, 2 + r() * 6, 1 + r() * 3, r() * Math.PI, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;

  // 5. Tall firs at the left of centre, and a few smaller ones near them.
  const tall: [number, number, number, string][] = [[0.3, 0.87, 0.58, "#2f3b31"], [0.355, 0.9, 0.36, "#4a3d37"], [0.25, 0.9, 0.3, "#3a4636"], [0.4, 0.91, 0.22, "#344032"], [0.07, 0.93, 0.26, "#2f3a30"]];
  for (const [fx, fb, fh, col] of tall) {
    fir(ctx, w * fx, h * fb, h * fh, col, r, "#8b9575");
    fir(ctx, w * fx + 2, h * fb, h * fh * 0.97, col, r, "#a39a7a");
  }
  // rose and ochre light pooling on the foreground
  for (const [cx, cy, rad, col] of [[0.2, 0.95, 0.22, "rgba(214,150,170,0.30)"], [0.62, 0.97, 0.25, "rgba(220,180,120,0.25)"], [0.85, 0.92, 0.18, "rgba(170,140,200,0.22)"]] as [number, number, number, string][]) {
    const g = ctx.createRadialGradient(w * cx, h * cy, 0, w * cx, h * cy, w * rad);
    g.addColorStop(0, col);
    g.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  }

  // 6. Impressionist pass: broad strokes in the colour already underneath, blended,
  //    then a finer pass for crisp texture.
  const dabPass = (count: number, minLen: number, maxLen: number, minW: number, maxW: number, jitter: number) => {
    const px = ctx.getImageData(0, 0, w, h).data;
    for (let i = 0; i < count; i++) {
      const x = Math.floor(r() * w), y = Math.floor(r() * h);
      const o = (y * w + x) * 4;
      const j = (r() - 0.5) * jitter;
      ctx.strokeStyle = `rgba(${px[o] + j},${px[o + 1] + j * 0.9},${px[o + 2] + j * 1.2},${0.3 + r() * 0.4})`;
      ctx.lineWidth = minW + r() * (maxW - minW);
      const sky = y < h * 0.45;
      const len = minLen + r() * (maxLen - minLen) * (sky ? 1.4 : 1);
      const a = (sky ? 0.05 : -0.9) + (r() - 0.5) * (sky ? 0.4 : 1.4);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.quadraticCurveTo(x + Math.cos(a) * len * 0.5 + (r() - 0.5) * 4, y + Math.sin(a) * len * 0.5, x + Math.cos(a) * len, y + Math.sin(a) * len);
      ctx.stroke();
    }
  };
  ctx.lineCap = "round";
  dabPass(Math.round((w * h) / 45), 8, 26, 2.5, 6, 30);
  ctx.save();
  ctx.filter = "blur(2.2px)";
  ctx.globalAlpha = 0.45;
  ctx.drawImage(c, 0, 0);
  ctx.restore();
  dabPass(Math.round((w * h) / 70), 3, 10, 1, 2.6, 24);

  // 7. A faint iridescent glaze, like light through varnish.
  const glaze = ctx.createLinearGradient(0, 0, w, h);
  glaze.addColorStop(0, "rgba(255,190,210,0.12)");
  glaze.addColorStop(0.45, "rgba(190,240,230,0.10)");
  glaze.addColorStop(1, "rgba(255,200,180,0.16)");
  ctx.fillStyle = glaze;
  ctx.fillRect(0, 0, w, h);

  // 8. Aged canvas: fine grain and hairline cracks.
  const img = ctx.getImageData(0, 0, w, h);
  const d = img.data;
  for (let i = 0; i < d.length; i += 4) {
    const n = (r() - 0.5) * 18;
    d[i] += n; d[i + 1] += n; d[i + 2] += n;
  }
  ctx.putImageData(img, 0, 0);
  ctx.strokeStyle = "rgba(60,45,35,0.10)";
  ctx.lineWidth = 0.6;
  for (let i = 0; i < 220; i++) {
    let x = r() * w, y = r() * h;
    ctx.beginPath();
    ctx.moveTo(x, y);
    for (let k = 0; k < 6; k++) {
      x += (r() - 0.5) * 40;
      y += (r() - 0.5) * 40;
      ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
  return c;
}

/** The painting as an image URL: from localStorage if painted before, otherwise painted now. */
export function landscapeUrl(): string | null {
  try {
    const cached = localStorage.getItem(VERSION);
    if (cached) return cached;
  } catch { /* storage unavailable */ }
  try {
    const url = painting(1600, 1000).toDataURL("image/jpeg", 0.86);
    try {
      localStorage.setItem(VERSION, url);
    } catch { /* too large for storage: fine, we just repaint next time */ }
    return url;
  } catch {
    return null;
  }
}
