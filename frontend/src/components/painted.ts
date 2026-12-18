/* An original painted landscape for BookPilot's background: a soft dawn sky with brushy
   streaks, drifting impressionistic clouds, layered hills with ragged painted edges, and
   canvas grain. Everything is generated SVG (no image files, no third-party artwork).
   Each layer is turned into a data-URL image once, so the browser rasterises it a single
   time and the drifting clouds are a cheap GPU translate, not a live SVG filter. */

const svgUrl = (svg: string) => `url("data:image/svg+xml,${encodeURIComponent(svg)}")`;

const SKY = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 1000" preserveAspectRatio="none">
<defs>
  <linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#d9e3e1"/>
    <stop offset=".38" stop-color="#ece9dc"/>
    <stop offset=".7" stop-color="#f6e6cc"/>
    <stop offset="1" stop-color="#f3d5b5"/>
  </linearGradient>
  <radialGradient id="sun" cx=".72" cy=".62" r=".42">
    <stop offset="0" stop-color="#fff4dc" stop-opacity=".95"/>
    <stop offset=".35" stop-color="#fbe2b8" stop-opacity=".55"/>
    <stop offset="1" stop-color="#fbe2b8" stop-opacity="0"/>
  </radialGradient>
  <filter id="streak" x="0" y="0" width="100%" height="100%">
    <feTurbulence type="fractalNoise" baseFrequency=".0016 .028" numOctaves="4" seed="7"/>
    <feColorMatrix values="0 0 0 0 .55  0 0 0 0 .5  0 0 0 0 .42  0 0 0 .55 -.18"/>
  </filter>
</defs>
<rect width="1600" height="1000" fill="url(#g)"/>
<rect width="1600" height="1000" fill="url(#sun)"/>
<rect width="1600" height="1000" filter="url(#streak)" opacity=".55"/>
</svg>`;

const cloud = (cx: number, cy: number, s: number) =>
  [[0, 0, 1], [-0.9, 0.15, 0.7], [0.95, 0.12, 0.75], [-0.35, -0.35, 0.65], [0.4, -0.3, 0.6], [1.7, 0.25, 0.45], [-1.6, 0.28, 0.42]]
    .map(([dx, dy, r]) => `<ellipse cx="${cx + dx * 90 * s}" cy="${cy + dy * 60 * s}" rx="${110 * r * s}" ry="${55 * r * s}"/>`)
    .join("");

const CLOUDS = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 3200 700" preserveAspectRatio="xMinYMin slice">
<defs>
  <filter id="paint" x="-20%" y="-50%" width="140%" height="200%">
    <feTurbulence type="fractalNoise" baseFrequency=".011 .02" numOctaves="3" seed="3" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="70" xChannelSelector="R" yChannelSelector="G" result="d"/>
    <feGaussianBlur in="d" stdDeviation="6"/>
  </filter>
  <linearGradient id="cg" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#fffdf7"/>
    <stop offset=".7" stop-color="#f7ecdc"/>
    <stop offset="1" stop-color="#e9d6c2"/>
  </linearGradient>
</defs>
<g filter="url(#paint)" fill="url(#cg)" opacity=".92">
  ${cloud(260, 170, 1.15)}${cloud(900, 330, 0.8)}${cloud(1380, 140, 1.3)}${cloud(2050, 300, 0.95)}${cloud(2700, 180, 1.1)}
  ${cloud(1860, 520, 0.55)}${cloud(520, 520, 0.6)}${cloud(3060, 470, 0.6)}
</g>
</svg>`;

// Ridges from far (hazy) to near (deeper green). Each path is a gentle irregular line.
const ridge = (base: number, amp: number, seed: number) => {
  let d = `M-120 1120 L-120 ${base}`;
  for (let x = -120; x <= 1720; x += 80) {
    const y = base - amp * (0.55 * Math.sin((x + seed * 97) / 210) + 0.3 * Math.sin((x + seed * 53) / 97) + 0.15 * Math.sin((x + seed * 31) / 41));
    d += ` L${x} ${y.toFixed(1)}`;
  }
  return d + " L1720 1120 Z";
};
const RIDGES: [number, number, string, number][] = [
  [560, 150, "#bfcbd0", 1],
  [690, 95, "#aebfa9", 2],
  [800, 70, "#93ad88", 3],
  [900, 48, "#77966f", 4],
];
const HILLS = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 1000" preserveAspectRatio="xMidYMax slice">
<defs>
  <filter id="brush" x="-5%" y="-10%" width="110%" height="120%">
    <feTurbulence type="fractalNoise" baseFrequency=".02 .06" numOctaves="3" seed="11" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="22" xChannelSelector="R" yChannelSelector="G" result="d"/>
    <feTurbulence type="fractalNoise" baseFrequency=".006 .09" numOctaves="4" seed="5" result="t"/>
    <feColorMatrix in="t" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 -.9 .62" result="tm"/>
    <feComposite in="tm" in2="d" operator="in" result="shade"/>
    <feMerge><feMergeNode in="d"/><feMergeNode in="shade"/></feMerge>
  </filter>
  <linearGradient id="mist" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#f6ecdc" stop-opacity=".0"/>
    <stop offset="1" stop-color="#f6ecdc" stop-opacity=".3"/>
  </linearGradient>
</defs>
${RIDGES.map(([b, a, c, s]) => `<path d="${ridge(b, a, s)}" fill="${c}" filter="url(#brush)"/>`).join("\n")}
<rect x="-120" y="560" width="1840" height="560" fill="url(#mist)"/>
</svg>`;

const GRAIN = `<svg xmlns="http://www.w3.org/2000/svg" width="240" height="240">
<filter id="n"><feTurbulence type="fractalNoise" baseFrequency=".85" numOctaves="2" stitchTiles="stitch"/>
<feColorMatrix values="0 0 0 0 .3  0 0 0 0 .24  0 0 0 0 .15  0 0 0 .5 0"/></filter>
<rect width="240" height="240" filter="url(#n)"/>
</svg>`;

export const PAINTED = {
  sky: svgUrl(SKY),
  clouds: svgUrl(CLOUDS),
  hills: svgUrl(HILLS),
  grain: svgUrl(GRAIN),
};
