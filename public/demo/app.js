// Restaurant simulation and interface. All times are in simulated seconds.
const $ = id => document.getElementById(id);
const rand = (a, b) => a + Math.random() * (b - a), pick = a => a[Math.random() * a.length | 0];
const esc = s => s.replace(/[&<>"]/g, c => `&#${c.charCodeAt(0)};`);
const mmss = s => `${String(s / 60 | 0).padStart(2, '0')}:${String((s | 0) % 60).padStart(2, '0')}`;
const mins = s => `${Math.max(1, Math.round(s / 60))} min`;
const plural = n => `${n} guest${n === 1 ? '' : 's'}`;

const WAITER_LIMIT = 300, CLEAN_LIMIT = 180;
const SERVERS = [['Asha', '#2f7d6b'], ['Rohan', '#b8693a'], ['Meera', '#7b5ea7'], ['Kabir', '#3f6db3'], ['Priya', '#b04a68']];
const NAMES = ['Sen', 'Kapoor', 'Iyer', 'Das', 'Mehta', 'Roy', 'Khan', 'Bose', 'Nair', 'Gupta', 'Dutta', 'Shah', 'Rao', 'Pillai'];

// number, x, y, shape (s square, r round, t tall), server
const LAYOUT = [
  [5, 90, 130, 's', 0], [6, 195, 130, 'r', 0], [2, 300, 140, 's', 0], [4, 90, 255, 'r', 0], [3, 195, 265, 's', 0], [1, 300, 265, 's', 0],
  [10, 80, 400, 's', 1], [11, 160, 400, 's', 1], [12, 240, 400, 's', 1], [13, 320, 400, 's', 1],
  [14, 80, 500, 's', 1], [15, 160, 500, 's', 1], [16, 240, 500, 's', 1], [17, 320, 500, 's', 1],
  [18, 430, 80, 'r', 2], [19, 520, 125, 'r', 2], [20, 430, 175, 'r', 2], [21, 520, 220, 'r', 2], [22, 430, 270, 'r', 2], [23, 520, 315, 'r', 2],
  [24, 425, 455, 't', 2], [25, 525, 455, 't', 2],
  [26, 635, 105, 't', 3], [27, 635, 280, 't', 3], [28, 635, 455, 't', 3],
  [29, 735, 75, 's', 3], [30, 735, 180, 's', 3], [31, 735, 285, 's', 3], [32, 735, 390, 's', 3], [33, 735, 495, 's', 3],
  [34, 830, 75, 'r', 4], [35, 830, 180, 'r', 4], [36, 830, 285, 'r', 4], [37, 830, 390, 'r', 4], [38, 830, 495, 'r', 4],
  [39, 925, 75, 's', 4], [40, 925, 180, 's', 4], [41, 925, 285, 's', 4], [42, 925, 390, 's', 4], [43, 925, 495, 's', 4]
];

let now = 19 * 3600 + 40 * 60, speed = 10, paused = false, nextArrival = now + 40, partyId = 0, section = null;
const queue = [];
const tables = {};
LAYOUT.forEach(([n, x, y, shape, server]) => {
  tables[n] = { n, x, y, shape, server, cap: shape === 't' ? 6 : shape === 'r' && n > 6 ? 2 : 4, state: 'free', guests: 0, since: now, served: false, seed: 0, busy: false };
});
const all = Object.values(tables), camera = [1, 2, 3, 4, 5, 6].map(n => tables[n]);

/* ---------- table events ---------- */
const expected = t => (32 + 5 * t.guests) * 60;
function seat(t, guests) {
  Object.assign(t, { state: 'seated', guests, since: now, served: false, busy: false, seed: Math.random() * 97 | 0,
    waiterDue: now + (Math.random() < .15 ? rand(330, 480) : rand(50, 260)), leaveDue: now + expected({ guests }) * rand(.8, 1.15) });
}
const serve = t => { t.served = true; t.busy = false; };
const leave = t => { Object.assign(t, { state: 'dirty', guests: 0, since: now, busy: false, cleanDue: now + rand(50, 260) }); toast(`CCTV: party left Table ${t.n}`); };
const clean = t => Object.assign(t, { state: 'free', since: now, busy: false });
const waitingLong = t => t.state === 'seated' && !t.served && now - t.since >= WAITER_LIMIT;
const dirtyLong = t => t.state === 'dirty' && now - t.since >= CLEAN_LIMIT;

/* ---------- waiters on camera ---------- */
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const waiters = [{ x: 5.6, y: 9.4, home: 5.6, path: [] }, { x: 8.2, y: 9.4, home: 8.2, path: [] }];
function sendWaiter(t, done) {
  const spot = Scene.TABLES[t.n];
  if (!spot) return done();
  const w = waiters.reduce((a, b) => b.path.length < a.path.length ? b : a);
  const near = { x: spot.x + (spot.x > 6 ? -1.05 : 1.05), y: spot.y + .95 };
  w.path.push({ x: near.x, y: 9.2 }, near, { wait: 1.4, done }, { x: near.x, y: 9.2 }, { x: w.home, y: 9.4 });
}
function moveWaiters(dt) {
  const v = 2.4 * (speed > 10 ? 2 : 1);
  waiters.forEach(w => {
    const p = w.path[0]; w.moving = false;
    if (!p) return;
    if (p.wait !== undefined) {
      if (p.done) { p.done(); p.done = null; }
      if ((p.wait -= dt) <= 0) w.path.shift();
      return;
    }
    const dx = p.x - w.x, dy = p.y - w.y, d = Math.hypot(dx, dy), step = v * dt;
    if (still || d <= step) { w.x = p.x; w.y = p.y; w.path.shift(); }
    else { w.x += dx / d * step; w.y += dy / d * step; w.moving = true; }
  });
}

/* ---------- queue ---------- */
const bestTable = size => all.filter(t => t.state === 'free' && t.cap >= size).sort((a, b) => a.cap - b.cap || a.since - b.since)[0];
const freeIn = t => t.state === 'free' ? 0 : t.state === 'dirty' ? 180 : Math.max(120, expected(t) - (now - t.since) + 180);
// Give each waiting party the table that opens first, in queue order.
function estimates() {
  const taken = new Set();
  return queue.map(p => {
    const t = all.filter(t => t.cap >= p.size && !taken.has(t.n)).sort((a, b) => freeIn(a) - freeIn(b) || a.cap - b.cap)[0];
    if (!t) return null;
    taken.add(t.n); return { t, wait: freeIn(t) };
  });
}
function addParty(name, size) { queue.push({ id: ++partyId, name, size, since: now }); }
function seatParty(id) {
  const i = queue.findIndex(p => p.id === id); if (i < 0) return;
  const t = bestTable(queue[i].size); if (!t) return;
  seat(t, queue[i].size); toast(`${queue[i].name} seated at Table ${t.n}`); queue.splice(i, 1);
}

function tick() {
  if (now >= nextArrival) {
    if (queue.length < 7) addParty(pick(NAMES), pick([1, 2, 2, 2, 3, 3, 4, 4, 5, 6]));
    nextArrival = now + rand(45, 125);
  }
  const ready = queue.find(p => now - p.since > 150 && bestTable(p.size));
  if (ready) seatParty(ready.id);
  all.forEach(t => {
    if (t.busy) return;
    if (t.state === 'seated' && !t.served && now >= t.waiterDue) { t.busy = true; const s = t.since; sendWaiter(t, () => t.state === 'seated' && t.since === s && serve(t)); }
    else if (t.state === 'seated' && t.served && now >= t.leaveDue) leave(t);
    else if (t.state === 'dirty' && now >= t.cleanDue) { t.busy = true; const s = t.since; sendWaiter(t, () => t.state === 'dirty' && t.since === s && clean(t)); }
  });
}

/* ---------- interface ---------- */
let toastTimer;
function toast(msg) { $('toast').textContent = msg; $('toast').classList.add('on'); clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').classList.remove('on'), 2600); }
// Rebuild a list only when its contents change, so buttons stay clickable.
const cache = {};
function setHTML(id, html) { if (cache[id] !== html) { cache[id] = html; $(id).innerHTML = html; } }

$('labels').innerHTML = camera.map(t => { const [x, y] = Scene.labelAt(t.n); return `<button type="button" class="tag" data-t="${t.n}" style="left:${x}%;top:${y}%"></button>`; }).join('');
const tags = [...document.querySelectorAll('.tag')];

const SIZE = { s: [54, 54], r: [58, 58], t: [60, 110] };
$('map').innerHTML = `<rect x="38" y="42" width="314" height="286" rx="14" fill="none" stroke="#a9a697" stroke-width="1.5" stroke-dasharray="6 6"/>
  <text x="54" y="70" font-size="14" fill="#5f6a6c">Camera 01</text>` + LAYOUT.map(([n, x, y, sh, sv]) => {
  const [w, h] = SIZE[sh];
  return `<g class="t" data-t="${n}" tabindex="0" role="button" transform="translate(${x} ${y})">
    <circle class="halo" r="48" fill="#d9483b" opacity="0"/>
    <rect class="shape" x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${sh === 'r' ? 29 : 9}" stroke="#0002"/>
    <text class="n" y="-1">${n}</text><text class="s" y="16"></text>
    <circle cx="${w / 2 - 4}" cy="${-h / 2 + 4}" r="7" fill="${SERVERS[sv][1]}" stroke="#f3f1ea" stroke-width="2"/></g>`;
}).join('');
const nodes = [...document.querySelectorAll('#map g.t')].map(g => ({ g, t: tables[g.dataset.t], shape: g.querySelector('.shape'), halo: g.querySelector('.halo'), n: g.querySelector('.n'), s: g.querySelector('.s') }));
const FILL = { free: '#cddcc8', seated: '#a9bfe2', dirty: '#cbb394', alert: '#c93f33' };

const clockText = () => { const h = (now / 3600 | 0) % 24, m = (now % 3600) / 60 | 0; return `${h % 12 || 12}:${String(m).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };
const statusText = t => t.state === 'free' ? `Free, seats ${t.cap}` : t.state === 'dirty' ? `Needs cleaning, ${mmss(now - t.since)}` : `${plural(t.guests)}, ${mmss(now - t.since)}, ${t.served ? 'served' : 'waiting for a waiter'}`;

function render() {
  $('clock').textContent = $('clock2').textContent = clockText();
  $('stamp').textContent = `CAM 01  ${String((now / 3600 | 0) % 24).padStart(2, '0')}:${mmss(now % 3600)}`;
  const busy = camera.filter(t => t.state === 'seated'), guests = busy.reduce((a, t) => a + t.guests, 0), cap = Math.floor(guests / 24 * 100);
  $('oTables').textContent = `${busy.length}/6`; $('oGuests').textContent = `${guests}/24`; $('oCap').textContent = `${cap}%`; $('oBar').style.width = `${cap}%`;

  tags.forEach(b => {
    const t = tables[b.dataset.t], id = String(t.n).padStart(2, '0');
    b.classList.toggle('seated', t.state === 'seated');
    b.style.setProperty('--c', { free: '#35d07f', seated: '#ff5638', dirty: '#f2b632' }[t.state]);
    const html = t.state === 'seated' ? `<small>TABLE ${id}</small><b>${t.guests} Guest${t.guests > 1 ? 's' : ''}</b><em>${mmss(now - t.since)}</em>` : `T${id} ${t.state === 'free' ? 'FREE' : 'CLEAN'}`;
    if (b._h !== html) b.innerHTML = b._h = html;
  });

  nodes.forEach(({ g, t, shape, halo, n, s }) => {
    const alert = waitingLong(t) || dirtyLong(t);
    shape.setAttribute('fill', FILL[alert ? 'alert' : t.state]); halo.setAttribute('opacity', alert ? .2 : 0);
    n.setAttribute('fill', alert ? '#fff' : '#1f2a2e'); s.setAttribute('fill', alert ? '#fff' : '#3d484b');
    s.textContent = t.state === 'free' ? `${t.cap}p` : `${(now - t.since) / 60 | 0}m`;
    g.classList.toggle('dim', section !== null && t.server !== section);
    g.setAttribute('aria-label', `Table ${t.n}. ${t.state === 'seated' ? plural(t.guests) : t.state === 'dirty' ? 'Needs cleaning' : 'Free'}`);
  });

  const alerts = all.filter(t => waitingLong(t) || dirtyLong(t)).sort((a, b) => a.since - b.since);
  $('alertCount').textContent = alerts.length || '';
  setHTML('alertList', alerts.map(t => {
    const w = t.state === 'seated';
    return `<li style="--c:${w ? '#ff7a61' : '#f2b632'}"><strong>Table ${t.n}<time data-since="${t.since}"></time></strong>
      <p>${w ? `${plural(t.guests)} waiting for ${SERVERS[t.server][0]}` : `Party left, not cleaned (${SERVERS[t.server][0]})`}</p>
      <button type="button" data-fix="${t.n}">${w ? 'Waiter arrived' : 'Mark cleaned'}</button></li>`;
  }).join('') || '<li class="none">Every table is looked after.</li>');
  document.querySelectorAll('[data-since]').forEach(e => e.textContent = mmss(now - e.dataset.since));

  const est = estimates();
  $('waitCount').textContent = queue.length || '';
  setHTML('waitList', queue.map((p, i) => {
    const open = bestTable(p.size), e = est[i];
    return `<li><div><b>${esc(p.name)}</b> · ${p.size}<small>${open ? `Table ${open.n} is free` : e ? `Table ${e.t.n} in about ${mins(e.wait)}` : 'No table fits yet'}</small></div>
      <button type="button" data-seat="${p.id}" ${open ? '' : 'disabled'}>Seat</button></li>`;
  }).join('') || '<li class="none">Nobody is waiting.</li>');

  setHTML('servers', SERVERS.map(([name, c], i) => {
    const mine = all.filter(t => t.server === i), on = mine.filter(t => t.state === 'seated');
    return `<button type="button" data-sec="${i}" aria-pressed="${section === i}"><i style="background:${c}"></i>${name}<small>${on.length} of ${mine.length} tables, ${plural(on.reduce((a, t) => a + t.guests, 0))}</small></button>`;
  }).join(''));
  const c = s => all.filter(t => t.state === s && !waitingLong(t) && !dirtyLong(t)).length;
  setHTML('counts', [['free', 'Free', c('free')], ['seated', 'Seated', c('seated')], ['dirty', 'Needs cleaning', c('dirty')], ['alert', 'Alert', alerts.length]].map(([k, l, n]) => `<li><i style="background:${FILL[k]}"></i>${l} ${n}</li>`).join(''));
  renderPop();
}

/* ---------- table popover ---------- */
let open = null, opener = null;
function showPop(n, el) {
  open = n; opener = el; cache.pop = null; $('pop').hidden = false; renderPop();
  const r = el.getBoundingClientRect(), p = $('pop').getBoundingClientRect();
  $('pop').style.left = `${Math.max(8, Math.min(innerWidth - p.width - 8, r.left + r.width / 2 - p.width / 2))}px`;
  $('pop').style.top = `${r.bottom + 8 + p.height > innerHeight ? Math.max(8, r.top - p.height - 8) : r.bottom + 8}px`;
  $('pop').querySelector('button')?.focus({ preventScroll: true });
}
function hidePop(back) { if (open === null) return; open = null; $('pop').hidden = true; if (back) opener.focus({ preventScroll: true }); }
function renderPop() {
  if (open === null) return;
  const t = tables[open];
  const acts = t.state === 'free' ? Array.from({ length: t.cap }, (_, i) => `<button type="button" data-act="seat" data-n="${i + 1}" aria-label="Seat ${plural(i + 1)}">${i + 1}</button>`).join('')
    : t.state === 'dirty' ? '<button type="button" data-act="clean">Mark cleaned</button>'
    : (t.served ? '' : '<button type="button" data-act="serve">Waiter arrived</button>') + '<button type="button" data-act="leave">Party left</button>';
  setHTML('pop', `<h3>Table ${t.n}</h3><p></p>${t.state === 'free' ? '<p style="margin:0 0 6px">Seat how many guests?</p>' : ''}<div class="acts">${acts}</div>`);
  $('pop').querySelector('p').textContent = statusText(t);
}

document.addEventListener('click', e => {
  const q = s => e.target.closest(s); let b;
  if (b = q('[data-act]')) { const t = tables[open], a = b.dataset.act; ({ seat: () => seat(t, +b.dataset.n), serve: () => serve(t), leave: () => leave(t), clean: () => clean(t) })[a](); hidePop(true); render(); return; }
  if (q('#pop')) return;
  if (b = q('[data-t]')) { showPop(+b.dataset.t, b); return; }
  hidePop();
  if (b = q('[data-fix]')) { const t = tables[b.dataset.fix]; t.state === 'seated' ? serve(t) : clean(t); render(); }
  else if (b = q('[data-seat]')) { seatParty(+b.dataset.seat); render(); }
  else if (b = q('[data-sec]')) { section = section === +b.dataset.sec ? null : +b.dataset.sec; render(); }
  else if (b = q('[data-speed]')) { speed = +b.dataset.speed; document.querySelectorAll('[data-speed]').forEach(x => x.setAttribute('aria-pressed', x === b)); }
  else if (b = q('[data-day]')) { day = +b.dataset.day; week(); }
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') hidePop(true);
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('g.t')) { e.preventDefault(); showPop(+e.target.dataset.t, e.target); }
});
addEventListener('scroll', () => hidePop(), { passive: true });
$('pause').onclick = () => { paused = !paused; $('pause').textContent = paused ? 'Resume' : 'Pause'; };
$('addParty').onsubmit = e => { e.preventDefault(); const n = $('pName').value.trim(); if (!n) return; addParty(n, +$('pSize').value); e.target.reset(); render(); };

/* ---------- weekly footfall (sample data) ---------- */
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], FULL = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const SHAPE = [14, 38, 56, 44, 20, 14, 18, 36, 68, 86, 70, 34], LEVEL = [.62, .66, .72, .8, 1.12, 1.3, 1.16];
const FOOT = LEVEL.map((l, d) => SHAPE.map((v, h) => Math.round(v * l * (1 + ((d * 7 + h * 5) % 9 - 4) / 45) * (d > 4 && h < 5 ? 1.25 : 1))));
const HOURS = SHAPE.map((_, i) => i + 11), hr = h => `${h % 12 || 12}${h < 12 ? 'am' : 'pm'}`;
const SHIFTS = [['Lunch', 0, 4], ['Afternoon', 4, 7], ['Dinner', 7, 12]], MAX = Math.max(...FOOT.flat());
let day = 5;
function week() {
  const mix = v => { const a = [18, 40, 52], b = [150, 196, 255], t = v / MAX; return `rgb(${a.map((x, i) => x + (b[i] - x) * t | 0)})`; };
  const focused = document.activeElement?.dataset?.day;
  $('heat').innerHTML = `<caption hidden>Guests per hour</caption><tr><th></th>${HOURS.map(h => `<th scope="col">${hr(h)}</th>`).join('')}</tr>` + FOOT.map((r, d) =>
    `<tr><th scope="row"><button type="button" data-day="${d}" aria-pressed="${d === day}">${DAYS[d]}</button></th>${r.map(v => `<td style="background:${mix(v)};color:${v / MAX > .56 ? '#07141a' : '#dbe8ec'}">${v}</td>`).join('')}</tr>`).join('');
  if (focused) document.querySelector(`[data-day="${focused}"]`).focus();
  const r = FOOT[day], peak = r.indexOf(Math.max(...r)), per = +$('ratio').value;
  $('planH').textContent = `${FULL[day]} staffing`;
  $('planPeak').textContent = `${r.reduce((a, b) => a + b)} guests, busiest at ${hr(HOURS[peak])}`;
  $('plan').innerHTML = '<tr><th>Shift</th><th>Peak hour</th><th>Waiters</th></tr>' + SHIFTS.map(([n, a, b]) => { const m = Math.max(...r.slice(a, b)); return `<tr><td>${n}, ${hr(a + 11)} to ${hr(b + 11)}</td><td>${m} guests</td><td>${Math.ceil(m / per)}</td></tr>`; }).join('');
  $('ratioOut').textContent = per;
}
$('ratio').oninput = week;

/* ---------- start mid-service ---------- */
all.forEach(t => {
  const r = Math.random();
  if (t.n > 6 && r < .8) { seat(t, 1 + (Math.random() * t.cap | 0)); const ago = rand(400, expected(t) * .95); t.since -= ago; t.leaveDue -= ago; t.served = true; }
  else if (t.n > 6 && r < .87) Object.assign(t, { state: 'dirty', since: now - rand(20, 120), cleanDue: now + rand(30, 200) });
});
seat(tables[4], 3); tables[4].since -= 262; tables[4].waiterDue = now + 220;
seat(tables[2], 2); tables[2].since -= 1500; tables[2].leaveDue = now + 500; tables[2].served = true;
Object.assign(tables[23], { state: 'dirty', since: now - 175, cleanDue: now + 260 });
addParty('Sen', 4); addParty('Iyer', 2); addParty('Mehta', 6);
queue.forEach((p, i) => p.since -= 100 - i * 40);
week();

let last = performance.now(), acc = 1;
function frame(ts) {
  const dt = Math.min(.1, (ts - last) / 1000); last = ts;
  if (!paused) { now += dt * speed; moveWaiters(dt); tick(); }
  if ((acc += dt) > .2) { acc = 0; render(); }
  Scene.draw(tables, waiters);
  requestAnimationFrame(frame);
}
render(); requestAnimationFrame(frame);
