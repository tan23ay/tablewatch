// Draws the camera view: a small 3D room projected onto a canvas.
const Scene = (() => {
  const W = 1000, H = 562, F = 720;
  const cam = { x: 6.7, y: -1.8, z: 5.2 }, p = 33 * Math.PI / 180;
  const cp = Math.cos(p), sp = Math.sin(p);
  const TOP = 0.76, HALF = 0.68, SEAT = 1.0;

  const TABLES = {
    1: { x: 9.5, y: 3.5 }, 2: { x: 10.8, y: 6.7 }, 3: { x: 6.2, y: 3.7 },
    4: { x: 2.7, y: 4.5, round: true }, 5: { x: 3.2, y: 7.9 }, 6: { x: 6.8, y: 7.5, round: true }
  };
  const SEATS = [[0, 1], [0, -1], [1, 0], [-1, 0]];

  const toCam = ([x, y, z]) => {
    const dx = x - cam.x, dy = y - cam.y, dz = z - cam.z;
    return [dx, dy * sp + dz * cp, dy * cp - dz * sp];
  };
  const toScreen = ([r, u, f]) => [W / 2 + F * r / f, H / 2 - F * u / f];
  const project = pt => toScreen(toCam(pt));
  const scale = pt => F / toCam(pt)[2];
  const depth = (x, y, z) => Math.hypot(x - cam.x, y - cam.y, z - cam.z);

  const canvas = document.getElementById('scene');
  let ctx = canvas.getContext('2d'), bg = null, k = 0;

  function poly(pts, fill, stroke, lw = 1) {
    const NEAR = 0.4, a = pts.map(toCam), out = [];
    a.forEach((c, i) => {
      const n = a[(i + 1) % a.length];
      if (c[2] >= NEAR) out.push(c);
      if ((c[2] >= NEAR) !== (n[2] >= NEAR)) {
        const t = (NEAR - c[2]) / (n[2] - c[2]);
        out.push(c.map((v, j) => v + (n[j] - v) * t));
      }
    });
    if (out.length < 3) return;
    ctx.beginPath();
    out.map(toScreen).forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
    ctx.closePath();
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.lineJoin = 'round'; ctx.stroke(); }
  }
  const shade = (rgb, m) => `rgb(${rgb.map(v => Math.min(255, v * m) | 0)})`;
  function box(x0, y0, z0, x1, y1, z1, c) {
    if (x0 > cam.x) poly([[x0, y0, z0], [x0, y1, z0], [x0, y1, z1], [x0, y0, z1]], shade(c, .62));
    if (x1 < cam.x) poly([[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], shade(c, .62));
    poly([[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], shade(c, .78));
    if (z1 < cam.z) poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], shade(c, 1));
  }
  function limb(a, b, r, color) {
    const A = project(a), B = project(b);
    ctx.strokeStyle = color; ctx.lineCap = 'round'; ctx.lineWidth = 2 * r * scale(a);
    ctx.beginPath(); ctx.moveTo(...A); ctx.lineTo(...B); ctx.stroke();
  }
  function ball(pt, r, color) {
    const [x, y] = project(pt);
    ctx.fillStyle = color; ctx.beginPath(); ctx.arc(x, y, r * scale(pt), 0, 7); ctx.fill();
  }
  function shadow(x, y, r) {
    const [sx, sy] = project([x, y, 0]), s = scale([x, y, 0]);
    ctx.fillStyle = 'rgba(40,36,32,.2)'; ctx.beginPath(); ctx.ellipse(sx, sy, r * s, r * s * .62, 0, 0, 7); ctx.fill();
  }
  const ring = (t, r, z, n = 28) => Array.from({ length: n }, (_, i) =>
    [t.x + r * Math.cos(i / n * 6.2832), t.y + r * Math.sin(i / n * 6.2832), z]);
  const outline = t => t.round ? ring(t, .8, TOP) :
    [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => [t.x + a * HALF, t.y + b * HALF, TOP]);

  function wallRect(side, a0, a1, z0, z1, fill) {
    const f = side === 'L' ? a => 0.02 : a => 12.98;
    poly([[f(), a0, z0], [f(), a1, z0], [f(), a1, z1], [f(), a0, z1]], fill);
  }
  const back = (x0, x1, z0, z1, fill) => poly([[x0, 10.98, z0], [x1, 10.98, z0], [x1, 10.98, z1], [x0, 10.98, z1]], fill);

  function room() {
    ctx.fillStyle = '#b5aea3'; ctx.fillRect(0, 0, W, H);
    poly([[0, -1, 0], [13, -1, 0], [13, 11, 0], [0, 11, 0]], '#b9b2a7');
    for (let i = 1; i < 13; i += 1.5) poly([[i, -1, 0], [i + .015, -1, 0], [i + .015, 11, 0], [i, 11, 0]], '#a69f94');
    for (let j = 0; j < 11; j += 1.5) poly([[0, j, 0], [13, j, 0], [13, j + .02, 0], [0, j + .02, 0]], '#a69f94');
    // light from the windows
    [[1.5, 3.6], [5, 7.2]].forEach(([a, b]) => poly([[13, a, 0], [13, b, 0], [9.6, b - .9, 0], [9.6, a - .9, 0]], 'rgba(255,250,235,.16)'));
    // walls
    poly([[0, 11, 0], [13, 11, 0], [13, 11, 3.6], [0, 11, 3.6]], '#a59c8e'); back(0, 13, 0, 1.15, '#33383b');
    poly([[0, -1, 0], [0, 11, 0], [0, 11, 3.6], [0, -1, 3.6]], '#b9b0a1'); wallRect('L', -1, 11, 0, 1.15, '#2b3033');
    poly([[13, -1, 0], [13, 11, 0], [13, 11, 3.6], [13, -1, 3.6]], '#8f877b'); wallRect('R', -1, 11, 0, .35, '#2b3033');
    // framed prints
    [[3.6, 4.9], [6.3, 7.4], [8.7, 9.6]].forEach(([a, b]) => {
      wallRect('L', a, b, 1.45, 2.75, '#1c1a18'); wallRect('L', a + .1, b - .1, 1.55, 2.65, '#54331f');
      const m = (a + b) / 2, r = (b - a) * .29;
      const disc = (q, c) => poly(Array.from({ length: 20 }, (_, i) => [.03, m + q * Math.cos(i * .3142), 2.05 + q * Math.sin(i * .3142)]), c);
      disc(r, '#e4d9c4'); disc(r * .72, '#c07a31'); disc(r * .35, '#dfb35c');
    });
    // windows
    [[1.5, 3.6], [5, 7.2], [8.2, 9.8]].forEach(([a, b]) => {
      wallRect('R', a, b, .4, 3.1, '#3a3f41'); wallRect('R', a + .08, b - .08, .5, 3, '#cfdadd'); wallRect('R', a + .08, b - .08, .5, 1.3, '#aebdc0');
    });
    // menu boards, fridge, counter
    [4.3, 6, 7.7].forEach(x => { back(x, x + 1.5, 1.75, 2.75, '#17191a'); for (let i = 0; i < 4; i++) back(x + .15, x + 1.1 - (i % 2) * .25, 2.5 - i * .19, 2.54 - i * .19, '#8f938f'); });
    box(10.6, 10.2, 0, 11.7, 10.95, 2.1, [42, 47, 50]);
    poly([[10.7, 10.19, .2], [11.6, 10.19, .2], [11.6, 10.19, 1.95], [10.7, 10.19, 1.95]], '#9fc0ca');
    for (let i = 0; i < 4; i++) for (let j = 0; j < 6; j++) box(10.76 + j * .14, 10.15, .3 + i * .42, 10.84 + j * .14, 10.18, .55 + i * .42, [[190, 70, 50], [70, 120, 80], [215, 180, 80]][(i + j) % 3]);
    box(3.9, 9.9, 0, 9.7, 10.5, 1.05, [140, 98, 62]); box(3.8, 9.82, 1.05, 9.8, 10.55, 1.13, [70, 60, 54]);
    box(4.5, 10, 1.13, 5.3, 10.4, 1.55, [120, 126, 128]); box(8.4, 10, 1.13, 8.8, 10.3, 1.45, [40, 42, 44]);
    // plants
    [[.8, 10.1], [12.3, 4.3]].forEach(([x, y]) => {
      shadow(x, y, .4); box(x - .2, y - .2, 0, x + .2, y + .2, .45, [96, 92, 86]);
      for (let i = 0; i < 16; i++) { const a = i * 2.4, r = .2 + (i % 4) * .1; limb([x, y, .5], [x + r * Math.cos(a), y + r * Math.sin(a), .85 + (i % 5) * .16], .035, i % 2 ? '#4d6243' : '#3b5038'); }
    });
  }

  const CLOTHES = ['#3c4a5e', '#a96f32', '#7a3f3a', '#5f6b52', '#8b8f94', '#2e3134', '#6b5577', '#c2b8a3'];
  const HAIR = ['#241c18', '#3a2a20', '#15130f', '#5a4030'], SKIN = ['#c99a78', '#a87652', '#8a5d40', '#deb595'];

  function chair(t, [a, b]) {
    const x = t.x + a * SEAT, y = t.y + b * SEAT, c = [66, 58, 54], h = .23;
    [[-1, -1], [1, -1], [-1, 1], [1, 1]].forEach(([i, j]) => limb([x + i * .19, y + j * .19, 0], [x + i * .19, y + j * .19, .44], .02, '#4a3527'));
    box(x - h, y - h, .42, x + h, y + h, .5, c);
  }
  function chairBack(t, [a, b]) {
    const x = t.x + a * (SEAT + .25), y = t.y + b * (SEAT + .25), w = a ? .03 : .23, d = b ? .03 : .23;
    box(x - w, y - d, .5, x + w, y + d, .95, [74, 65, 60]);
  }
  function guest(t, [a, b], seed) {
    const x = t.x + a * SEAT, y = t.y + b * SEAT, c = CLOTHES[seed % 8], px = b ? .17 : 0, py = a ? .17 : 0;
    const sway = Math.sin(performance.now() / 1400 + seed) * .025;
    [1, -1].forEach(s => limb([x + s * px * .6, y + s * py * .6, .55], [x - a * .4 + s * px * .6, y - b * .4 + s * py * .6, .55], .09, '#2d3238'));
    limb([x, y, .62], [x - a * .05 + sway, y - b * .05, 1.0], .2, c);
    [1, -1].forEach(s => limb([x + s * px * 1.2, y + s * py * 1.2, .98], [x - a * .38 + s * px * .7, y - b * .38 + s * py * .7, .84], .06, c));
    ball([x - a * .08 + sway, y - b * .08, 1.33], .135, SKIN[(seed >> 2) % 4]);
    ball([x - a * .04 + sway, y - b * .04, 1.38], .135, HAIR[(seed >> 1) % 4]);
  }
  function waiter(w) {
    const s = w.moving ? Math.sin(performance.now() / 90) * .16 : 0;
    shadow(w.x, w.y, .3);
    limb([w.x - .09, w.y + s, .08], [w.x - .08, w.y, .85], .075, '#1d2022'); limb([w.x + .09, w.y - s, .08], [w.x + .08, w.y, .85], .075, '#1d2022');
    limb([w.x, w.y, .9], [w.x, w.y, 1.36], .19, '#22272b'); limb([w.x, w.y - .06, .72], [w.x, w.y - .06, 1.0], .17, '#4f6275');
    limb([w.x + .22, w.y, 1.36], [w.x + .26, w.y - .28, 1.08], .055, '#22272b'); limb([w.x - .22, w.y, 1.36], [w.x - .24, w.y - s, .95], .055, '#22272b');
    ball([w.x, w.y, 1.66], .13, '#a87652'); ball([w.x, w.y + .02, 1.71], .13, '#1a1714');
  }
  function tableBody(t, dirty) {
    const wood = [116, 84, 58];
    if (t.round) { limb([t.x, t.y, 0], [t.x, t.y, .7], .07, '#4a3527'); poly(ring(t, .8, TOP - .06), shade(wood, .7)); poly(ring(t, .8, TOP), shade(wood, 1.1)); }
    else { [[-1, 1], [1, 1], [-1, -1], [1, -1]].forEach(([i, j]) => limb([t.x + i * .6, t.y + j * .6, 0], [t.x + i * .6, t.y + j * .6, .7], .035, '#4a3527')); box(t.x - HALF, t.y - HALF, TOP - .07, t.x + HALF, t.y + HALF, TOP, wood); }
    box(t.x - .12, t.y + .02, TOP, t.x + .12, t.y + .1, TOP + .17, [225, 222, 212]);
    if (dirty) [[-.35, -.3], [.35, -.2], [.3, .35], [-.4, .25]].forEach(([a, b]) => { poly(ring({ x: t.x + a, y: t.y + b }, .15, TOP + .01, 14), '#e9e5dc'); poly(ring({ x: t.x + a, y: t.y + b }, .08, TOP + .015, 10), '#a5713d'); });
  }

  const COL = { free: '53,208,127', seated: '255,86,56', dirty: '242,182,50' };
  let noise;
  function makeNoise() {
    noise = document.createElement('canvas'); noise.width = noise.height = 256;
    const c = noise.getContext('2d'), d = c.createImageData(256, 256);
    for (let i = 0; i < d.data.length; i += 4) { d.data[i] = d.data[i + 1] = d.data[i + 2] = Math.random() * 255; d.data[i + 3] = 20; }
    c.putImageData(d, 0, 0);
  }

  function resize() {
    const want = Math.max(.5, Math.min(2, canvas.clientWidth * devicePixelRatio / W));
    if (Math.abs(want - k) < .01) return;
    k = want; canvas.width = W * k; canvas.height = H * k;
    bg = document.createElement('canvas'); bg.width = canvas.width; bg.height = canvas.height;
    const main = ctx; ctx = bg.getContext('2d'); ctx.scale(k, k); room(); ctx = main;
  }

  // tables: {1..6: {state, guests, seed}}, waiters: [{x, y, moving}]
  function draw(tables, waiters) {
    resize(); if (!noise) makeNoise();
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.drawImage(bg, 0, 0); ctx.setTransform(k, 0, 0, k, 0, 0);
    const items = [], add = (x, y, z, fn) => items.push([depth(x, y, z), fn]);
    for (const id in TABLES) {
      const t = TABLES[id], s = tables[id];
      shadow(t.x, t.y, 1.05);
      add(t.x, t.y, .7, () => tableBody(t, s.state === 'dirty'));
      SEATS.forEach((q, i) => {
        const x = t.x + q[0] * SEAT, y = t.y + q[1] * SEAT;
        add(x, y, .3, () => chair(t, q));
        add(x + q[0] * .25, y + q[1] * .25, .7, () => chairBack(t, q));
        if (s.state === 'seated' && i < s.guests) add(x, y - .02, .9, () => guest(t, q, s.seed + i * 5));
      });
    }
    waiters.forEach(w => add(w.x, w.y, .9, () => waiter(w)));
    items.sort((a, b) => b[0] - a[0]).forEach(i => i[1]());
    const g = ctx.createRadialGradient(W / 2, H / 2, 260, W / 2, H / 2, 640);
    g.addColorStop(0, 'rgba(8,14,16,.06)'); g.addColorStop(1, 'rgba(8,14,16,.55)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    ctx.save(); ctx.translate(-Math.random() * 200, -Math.random() * 200); ctx.fillStyle = ctx.createPattern(noise, 'repeat'); ctx.fillRect(0, 0, W + 200, H + 200); ctx.restore();
    for (const id in TABLES) { const c = COL[tables[id].state]; poly(outline(TABLES[id]), `rgba(${c},.42)`, `rgb(${c})`, 3); }
  }
  const labelAt = id => { const t = TABLES[id], [x, y] = project([t.x, t.y, TOP]); return [x / W * 100, y / H * 100]; };
  return { draw, labelAt, TABLES };
})();
