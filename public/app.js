// Owner's live view. Polls the API while the page is visible.
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const mmss = s => { s = Math.max(0, s | 0); const h = s / 3600 | 0; return `${h ? h + ':' : ''}${String((s % 3600) / 60 | 0).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; };
const guestsText = n => `${n} guest${n === 1 ? '' : 's'}`;
const COL = { free: '#1c7c54', seated: '#c0392b', dirty: '#b7791f', off: '#8a948f' };

let data = null, skew = 0, camId = null, tab = '', pending = {}, failed = false;
const serverNow = () => Date.now() / 1000 + skew;

async function api(path, method = 'GET', body) {
  if (window.DEMO) return DEMO.api(path, method, body);
  const r = await fetch('/api' + path, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body && JSON.stringify(body) });
  if (r.status === 401) { try { sessionStorage.setItem('next', location.hash); } catch {} location.replace('/login.html'); throw new Error('Signed out'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'The site had a problem. Try again.');
  return d;
}
const cache = {};
function setHTML(id, html) { if (cache[id] !== html) { cache[id] = html; $(id).innerHTML = html; return true; } }
function say(id, text, bad) { $(id).textContent = text; $(id).className = 'msg ' + (bad ? 'bad' : 'good'); }

/* ---------- live data ---------- */
// Every table on every camera, joined with its latest state.
function tables() {
  return data.cameras.flatMap(c => c.zones.filter(z => z.kind === 'table').map(z => {
    const s = c.state.tables?.[z.id], key = c.id + '/' + z.id, on = c.live && c.state.online && !!s;
    const t = { key, cam: c, z, on, state: s?.state || 'free', guests: s?.guests || 0, since: s?.since || 0, attended: !!s?.attended, alert: on && !!s?.alert };
    const p = pending[key];
    if (p) {
      // Show a button press at once; the connector confirms within a few seconds.
      if (Date.now() > p.until || p.from !== t.state + t.attended) delete pending[key];
      else ({ attended: () => { t.attended = true; t.alert = false; }, cleaned: () => { t.state = 'free'; t.alert = false; }, clear: () => { t.state = 'free'; t.alert = false; },
        left: () => { t.state = 'dirty'; t.since = p.at; t.alert = false; } })[p.action]();
    }
    return t;
  }));
}
async function act(t, action) {
  pending[t.key] = { action, from: t.state + t.attended, at: serverNow(), until: Date.now() + 20000 };
  render();
  try { await api(`/cameras/${t.cam.id}/tables/${t.z.id}/action`, 'POST', { action }); }
  catch (e) { delete pending[t.key]; status(e.message, COL.seated); }
}
function status(text, color) { $('status').textContent = text; $('status').style.setProperty('--c', color); }

let polling = false;
async function poll() {
  if (polling || document.hidden) return;
  polling = true;
  try {
    data = await api('/live'); skew = data.now - Date.now() / 1000; failed = false;
  } catch (e) { failed = true; status('No connection to the website', COL.seated); }
  polling = false;
  if (!data) return;
  if (!data.cameras.some(c => c.id === camId)) camId = data.cameras[0]?.id || null;
  render();
}
setInterval(poll, 2500); document.addEventListener('visibilitychange', poll);
setInterval(() => data && render(), 1000);

/* ---------- live page ---------- */
const est = (t, stay) => t.state === 'free' ? 0 : t.state === 'dirty' ? data.clean_minutes * 60 : stay ? Math.max(120, stay - (serverNow() - t.since)) + data.clean_minutes * 60 : null;

function picture(box, cam, polygons, tags) {
  const id = cam?.id || 'none';
  if (box._cam !== id) { box._cam = id; box._at = 0; box.innerHTML = '<img alt="" hidden><svg viewBox="0 0 1 1" preserveAspectRatio="none"></svg><div></div><p class="empty"></p><span class="stamp num"></span>'; box._tags = box._svg = null; box.style.aspectRatio = ''; }
  const [img, svg, layer, empty, stamp] = box.children;
  if (cam && cam.frame_at && cam.frame_at !== box._at) {
    box._at = cam.frame_at;
    const next = new Image();
    next.onload = () => { if (box._cam !== cam.id) return; img.src = next.src; img.hidden = false; box.style.aspectRatio = `${next.naturalWidth}/${next.naturalHeight}`; };
    next.src = cam.picture || `/api/cameras/${cam.id}/frame?t=${cam.frame_at}`;
  }
  empty.innerHTML = !cam ? (box.id === 'edit' ? 'Your camera picture appears here once step 1 is done.' : 'No camera is connected yet.') : !cam.frame_at ? 'Waiting for the first picture. This takes a few seconds.' : '';
  if (box._svg !== polygons) svg.innerHTML = box._svg = polygons;
  if (box._tags !== tags) layer.innerHTML = box._tags = tags;
  const age = cam?.frame_at ? serverNow() - cam.frame_at : 0;
  stamp.textContent = cam?.frame_at ? (age > 25 ? `Picture from ${mmss(age)} ago` : new Date(cam.frame_at * 1000).toLocaleTimeString()) : '';
}
const centre = z => [0, 1].map(i => z.points.reduce((a, p) => a + p[i], 0) / z.points.length * 100);
const shape = (z, c, tint = '26') => `<polygon points="${z.points.map(p => p.join(',')).join(' ')}" fill="${c}${tint}" stroke="${c}"/>`;

const act1 = t => t.state === 'seated' ? (t.attended ? ['left', 'Party left'] : ['attended', 'Waiter arrived']) : t.state === 'dirty' ? ['cleaned', 'Mark cleaned'] : null;
const look = t => !t.on ? ['No video', COL.off] : t.state === 'free' ? ['Free', COL.free] : t.state === 'dirty' ? ['Needs cleaning', COL.dirty] : [t.alert ? 'Waiting for service' : t.attended ? 'Seated, served' : 'Seated', COL.seated];
const button = (t, a, cls = '') => `<button type="button" class="${cls}" data-do="${a[0]}" data-key="${t.key}">${a[1]}</button>`;

function render() {
  const now = serverNow(), ts = tables();
  const live = data.connectors.filter(c => now - c.last_seen < 45), dark = data.cameras.filter(c => !(c.live && c.state.online));
  if (failed) status('No connection to the website', COL.seated);
  else if (!data.connectors.length) status('Not set up yet', COL.off);
  else if (!live.length) status('The restaurant PC is offline', COL.seated);
  else if (dark.length) status(`No video from ${dark.map(c => c.name).join(', ')}`, COL.dirty);
  else status('Live', COL.free);
  if (tab === 'setup') renderSetup();
  if (tab !== 'floor') return;

  const todo = !data.connectors.length ? 'Connect your cameras to start.' : !data.cameras.length ? 'The PC is connected. Choose your cameras in the TableWatch app on it.' : !ts.length ? 'Your cameras are connected. Mark your tables next.' : '';
  $('todo').hidden = !todo; $('todoText').textContent = todo;
  const seated = ts.filter(t => t.on && t.state === 'seated'), guests = seated.reduce((a, t) => a + t.guests, 0), seats = ts.reduce((a, t) => a + t.z.seats, 0);
  setHTML('oTables', `${seated.length} <small>of ${ts.length}</small>`); setHTML('oGuests', `${guests} <small>of ${seats} seats</small>`); $('oFree').textContent = ts.filter(t => t.on && t.state === 'free').length;
  const queues = data.cameras.filter(c => c.live && c.state.queue != null);
  $('oQueueBox').hidden = !queues.length; $('oQueue').textContent = queues.reduce((a, c) => a + c.state.queue, 0);

  const cam = data.cameras.find(c => c.id === camId), mine = ts.filter(t => t.cam.id === camId);
  $('camName').textContent = cam?.name || 'Camera';
  setHTML('camtabs', data.cameras.length > 1 ? data.cameras.map(c => `<button type="button" data-cam="${c.id}" aria-pressed="${c.id === camId}">${esc(c.name)}</button>`).join('') : '');
  picture($('shot'), cam, mine.map(t => shape(t.z, look(t)[1], t.alert ? '66' : '22')).join(''), mine.map(t => {
    const [x, y] = centre(t.z), l = look(t);
    return `<button type="button" class="tag" data-t="${t.key}" style="left:${x}%;top:${y}%;--c:${l[1]}"><b>${esc(t.z.name)}</b>${t.on && t.state === 'seated' ? `${guestsText(t.guests)}<br><time data-since="${t.since}"></time>` : l[0]}</button>`;
  }).join(''));

  const alerts = ts.filter(t => t.alert).sort((a, b) => a.since - b.since), where = t => data.cameras.length > 1 ? `, ${esc(t.cam.name)}` : '';
  $('alertCount').textContent = alerts.length || '';
  setHTML('alertList', alerts.map(t => `<li><div class="top"><span>${esc(t.z.name)}</span><time data-since="${t.since}"></time></div><p>${t.state === 'seated' ? `${guestsText(t.guests)} waiting for a waiter` : 'Empty and not yet cleaned'}${where(t)}</p>${button(t, act1(t), 'main')}</li>`).join('')
    || `<li class="none">${ts.length ? `Nothing needs attention. A table appears here when guests wait ${data.wait_minutes} minutes for a waiter, or it stays uncleaned for ${data.clean_minutes}.` : 'Tables that need service will appear here.'}</li>`);
  document.title = `${alerts.length ? `(${alerts.length}) ` : ''}${$('rname').textContent}`;

  setHTML('tableBox', ts.length ? `<table class="tables"><thead><tr><th>Table</th><th>Status</th><th>Guests</th><th>Time</th><th><span class="mute">Update</span></th></tr></thead><tbody>${ts.map(t => {
    const l = look(t), a = t.on && act1(t);
    return `<tr class="${t.alert ? 'alert' : ''}"><td><b style="font-weight:500">${esc(t.z.name)}</b></td><td><span class="state" style="--c:${l[1]}">${l[0]}</span></td><td>${t.on && t.state === 'seated' ? `${t.guests} of ${t.z.seats}` : `<span class="mute">Seats ${t.z.seats}</span>`}</td><td>${t.on && t.state !== 'free' ? `<time data-since="${t.since}"></time>` : ''}</td><td>${a ? button(t, a) : ''}</td></tr>`;
  }).join('')}</tbody></table>` : '<p class="none">No tables are marked yet.</p>');

  // Match waiting parties to tables, first come first served.
  const taken = new Set();
  setHTML('waitList', data.waitlist.map(p => {
    const fit = ts.filter(t => t.on && t.z.seats >= p.size && !taken.has(t.key)).map(t => [t, est(t, data.stay)]).filter(x => x[1] !== null).sort((a, b) => a[1] - b[1] || a[0].z.seats - b[0].z.seats)[0];
    if (fit) taken.add(fit[0].key);
    const text = !fit ? (ts.some(t => t.z.seats >= p.size) ? 'No free table yet' : 'No table seats this many') : fit[1] === 0 ? `${esc(fit[0].z.name)} is free` : `${esc(fit[0].z.name)} in about ${Math.ceil(fit[1] / 60)} min`;
    return `<li><div><b>${esc(p.name)}</b>, ${guestsText(p.size)}<small>${text}</small></div><button type="button" data-party="${esc(p.id)}">Remove</button></li>`;
  }).join('') || '<li class="mute">Nobody is waiting.</li>');
  document.querySelectorAll('[data-since]').forEach(e => e.textContent = mmss(now - e.dataset.since));
  renderPop(ts);
}

/* ---------- table popover ---------- */
let open = null;
function showPop(key, el) {
  open = key; cache.pop = null; $('pop').hidden = false; renderPop(tables());
  const r = el.getBoundingClientRect(), p = $('pop').getBoundingClientRect();
  $('pop').style.left = `${Math.max(8, Math.min(innerWidth - p.width - 8, r.left + r.width / 2 - p.width / 2))}px`;
  $('pop').style.top = `${r.bottom + 8 + p.height > innerHeight ? Math.max(8, r.top - p.height - 8) : r.bottom + 8}px`;
  $('pop').querySelector('button')?.focus({ preventScroll: true });
}
function hidePop() { open = null; $('pop').hidden = true; }
function renderPop(ts) {
  if (!open) return;
  const t = ts.find(t => t.key === open); if (!t) return hidePop();
  const b = (a, l, c) => button(t, [a, l], c);
  setHTML('pop', `<h3>${esc(t.z.name)}</h3><p class="num"></p><div class="acts">${!t.on ? '' : t.state === 'seated' ? (t.attended ? '' : b('attended', 'Waiter arrived', 'main')) + b('left', 'Party left') + b('clear', 'Nobody is seated here') : t.state === 'dirty' ? b('cleaned', 'Mark cleaned', 'main') : ''}</div>`);
  $('pop').querySelector('p').textContent = !t.on ? 'No video from this camera.' : t.state === 'free' ? `Free, seats ${t.z.seats}` : t.state === 'dirty' ? `Needs cleaning, ${mmss(serverNow() - t.since)}` : `${guestsText(t.guests)}, ${mmss(serverNow() - t.since)}, ${t.attended ? 'served' : 'waiting for a waiter'}`;
}

/* ---------- setup: connectors and table areas ---------- */
let editCam = null, zones = [], pts = [], dirty = false;
function pickCam(id) { editCam = id; const c = data.cameras.find(c => c.id === id); zones = c ? structuredClone(c.zones) : []; pts = []; dirty = false; cache.zoneList = null; }
function renderSetup() {
  const now = serverNow();
  setHTML('conList', data.connectors.map(c => {
    const on = now - c.last_seen < 45, cams = data.cameras.filter(x => x.connector_id === c.id);
    return `<li><div><b style="font-weight:500">${esc(c.name)}</b><br><span class="mute">${cams.length ? cams.map(x => esc(x.name)).join(', ') : 'No cameras chosen yet'}</span></div><span class="state" style="--c:${on ? COL.free : COL.seated}">${on ? 'Online' : 'Offline'}</span><button type="button" data-uncon="${c.id}">Remove</button></li>`;
  }).join(''));
  $('download').className = data.connectors.length ? 'btn' : 'btn main';
  $('download').textContent = data.connectors.length ? 'Download again or for another PC' : 'Download TableWatch for Windows';
  if (!data.cameras.some(c => c.id === editCam)) pickCam(data.cameras[0]?.id || null);
  setHTML('editTabs', data.cameras.length > 1 ? data.cameras.map(c => `<button type="button" data-edit="${c.id}" aria-pressed="${c.id === editCam}">${esc(c.name)}</button>`).join('') : '');
  drawEdit();
}
function drawEdit() {
  const cam = data.cameras.find(c => c.id === editCam);
  const dots = pts.map(p => `<line x1="${p[0]}" y1="${p[1]}" x2="${p[0]}" y2="${p[1]}" stroke="#e0a100" stroke-width="12" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`).join('');
  picture($('edit'), cam, zones.map(z => shape(z, z.kind === 'queue' ? '#2f62b5' : COL.free)).join('') + (pts.length ? shape({ points: pts }, '#e0a100') + dots : ''),
    zones.map(z => { const [x, y] = centre(z); return `<span class="tag" style="left:${x}%;top:${y}%;--c:${z.kind === 'queue' ? '#2f62b5' : COL.free}">${esc(z.name)}</span>`; }).join(''));
  $('editTools').hidden = !cam; if (!cam) return;
  $('undo').hidden = !pts.length; $('addTable').hidden = $('addQueue').hidden = pts.length < 3; $('auto').hidden = $('drawHint').hidden = pts.length >= 3;
  // Leave the list alone while someone is typing in it.
  if (!$('zoneList').contains(document.activeElement) || !cache.zoneList) setHTML('zoneList', zones.map((z, i) => `<li><input class="nm" data-zi="${i}" data-f="name" maxlength="30" value="${esc(z.name)}" aria-label="Name">${z.kind === 'table' ? `<label>Seats <input type="number" min="1" max="30" data-zi="${i}" data-f="seats" value="${z.seats}"></label>` : '<span class="mute">Counts people waiting at the door</span>'}<button type="button" data-zdel="${i}">Delete</button></li>`).join(''));
}
$('edit').addEventListener('click', e => {
  if (!editCam || pts.length >= 20) return;
  const r = $('edit').getBoundingClientRect(), f = v => Math.round(Math.min(1, Math.max(0, v)) * 1e4) / 1e4;
  pts.push([f((e.clientX - r.left) / r.width), f((e.clientY - r.top) / r.height)]); drawEdit();
});
function addZone(kind, points = pts) {
  let n = 1; while (zones.some(z => z.name === (kind === 'table' ? `Table ${n}` : `Door queue ${n}`))) n++;
  zones.push({ id: Array.from(crypto.getRandomValues(new Uint8Array(5)), b => b.toString(16).padStart(2, '0')).join(''), name: `${kind === 'table' ? 'Table' : 'Door queue'} ${n}`, kind, seats: 4, points });
  if (points === pts) pts = [];
  dirty = true; cache.zoneList = null; say('zoneMsg', 'Not saved yet', true); drawEdit();
}
// Use the furniture the PC has spotted, widened to take in the chairs.
$('auto').onclick = () => {
  const cam = data.cameras.find(c => c.id === editCam), clip = v => Math.round(Math.min(1, Math.max(0, v)) * 1e4) / 1e4;
  const fresh = (cam.state.found || []).filter(([a, b, c, d]) => !zones.some(z => { const [x, y] = centre(z).map(v => v / 100); return x > a && x < c && y > b && y < d; }));
  fresh.sort((p, q) => Math.round(p[1] * 4) - Math.round(q[1] * 4) || p[0] - q[0]).forEach(([a, b, c, d]) => {
    const w = (c - a) * .22, h = (d - b) * .22;
    addZone('table', [[a - w, b - h * 1.6], [c + w, b - h * 1.6], [c + w, d + h], [a - w, d + h]].map(p => p.map(clip)));
  });
  if (fresh.length) say('zoneMsg', `${fresh.length} added. Check them, set the seats, then save.`, false);
  else say('zoneMsg', zones.length ? 'No more tables found. Click the corners of any that are missing.' : 'No tables found. It works best when the room is empty. You can also click the corners yourself.', true);
};
$('undo').onclick = () => { pts.pop(); drawEdit(); };
$('addTable').onclick = () => addZone('table'); $('addQueue').onclick = () => addZone('queue');
$('zoneList').addEventListener('input', e => { const { zi, f } = e.target.dataset; if (!f) return; zones[zi][f] = f === 'seats' ? +e.target.value : e.target.value; dirty = true; say('zoneMsg', 'Not saved yet', true); });
$('saveZones').onclick = async () => {
  if (zones.some(z => !z.name.trim() || !(z.seats >= 1 && z.seats <= 30))) return say('zoneMsg', 'Give every table a name and between 1 and 30 seats.', true);
  try { await api(`/cameras/${editCam}/zones`, 'PUT', { zones }); dirty = false; say('zoneMsg', 'Saved'); poll(); } catch (e) { say('zoneMsg', e.message, true); }
};
addEventListener('beforeunload', e => { if (dirty) e.preventDefault(); });

/* ---------- alerts on this device ---------- */
let canPush = !window.DEMO && 'serviceWorker' in navigator && 'PushManager' in window;
const worker = canPush ? navigator.serviceWorker.register('/sw.js').then(() => navigator.serviceWorker.ready).catch(() => { canPush = false; }) : null;
const sub = async () => (await worker)?.pushManager.getSubscription() ?? null;
async function pushState() {
  await worker;
  if (!canPush) { $('pushOn').disabled = true; return say('pushMsg', window.DEMO ? 'Alerts are not available in the demonstration.' : 'This browser cannot show alerts. On an iPhone, open TableWatch from the Home Screen.', true); }
  const on = !!await sub(); $('pushOn').hidden = on; $('pushTest').hidden = $('pushOff').hidden = !on;
}
$('pushOn').onclick = async () => {
  try {
    if (await Notification.requestPermission() !== 'granted') return say('pushMsg', 'Alerts are blocked. Allow notifications for this site in the browser settings.', true);
    const { key } = await api('/push/key'), raw = atob(key.replace(/-/g, '+').replace(/_/g, '/'));
    const s = await (await worker).pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: Uint8Array.from(raw, c => c.charCodeAt(0)) });
    const j = s.toJSON(); await api('/push/subscribe', 'POST', { endpoint: j.endpoint, keys: j.keys });
    say('pushMsg', 'Alerts are on for this device.');
  } catch (e) { say('pushMsg', e.message, true); }
  pushState();
};
async function pushRemove() { const s = await sub(); if (s) { await api('/push/unsubscribe', 'POST', { endpoint: s.endpoint }); await s.unsubscribe(); } }
$('pushOff').onclick = async () => { try { await pushRemove(); say('pushMsg', 'Alerts are off for this device.'); } catch (e) { say('pushMsg', e.message, true); } pushState(); };
$('pushTest').onclick = async () => { try { const r = await api('/push/test', 'POST'); say('pushMsg', r.sent ? 'Test sent.' : 'The test could not be delivered. Turn alerts off and on again.', !r.sent); } catch (e) { say('pushMsg', e.message, true); } };
$('limits').onsubmit = async e => { e.preventDefault(); try { await api('/settings', 'PUT', { wait_minutes: +$('waitMin').value, clean_minutes: +$('cleanMin').value }); say('limitMsg', 'Saved.'); } catch (x) { say('limitMsg', x.message, true); } };

/* ---------- week ---------- */
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], hr = h => `${h % 12 || 12}${h % 24 < 12 ? 'am' : 'pm'}`;
let wk = null, day = null;
async function loadWeek() { try { wk = await api('/week'); day = null; renderWeek(); } catch (e) { $('noWeek').hidden = false; $('noWeek').textContent = e.message; } }
function renderWeek() {
  const min = s => s == null ? '<small>No data</small>' : `${Math.round(s / 60)} min`;
  $('noWeek').hidden = !!wk.parties; $('noWeek').textContent = 'No visits recorded yet. A visit is counted when the party leaves.';
  $('figs').innerHTML = [['Parties', wk.parties.toLocaleString()], ['Guests', wk.guests.toLocaleString()], ['Average stay', min(wk.stay)], ['Average wait for a waiter', min(wk.waited)]].map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join('');
  $('weekGrid').hidden = !wk.parties; if (!wk.parties) return;
  const g = Array.from({ length: 7 }, () => Array(24).fill(0)); wk.hours.forEach(r => g[r.weekday][r.hour] += r.guests);
  const used = wk.hours.map(r => r.hour), a = Math.min(11, ...used), b = Math.max(22, ...used), hours = Array.from({ length: b - a + 1 }, (_, i) => a + i), max = Math.max(...g.flat());
  if (day === null) day = g.map(r => r.reduce((x, y) => x + y)).reduce((best, v, i, all) => v > all[best] ? i : best, 0);
  const mix = t => `rgb(${[237, 242, 240].map((x, i) => x + ([14, 90, 69][i] - x) * t | 0)})`;
  $('heat').innerHTML = `<tr><th></th>${hours.map(h => `<th scope="col">${hr(h)}</th>`).join('')}</tr>` + g.map((r, d) => `<tr><th scope="row"><button type="button" data-day="${d}" aria-pressed="${d === day}">${DAYS[d]}</button></th>${hours.map(h => `<td style="background:${mix(r[h] / max)};color:${r[h] / max > .5 ? '#fff' : '#16211d'}">${r[h] || ''}</td>`).join('')}</tr>`).join('');
  const r = g[day], total = r.reduce((x, y) => x + y), per = +$('ratio').value;
  $('planH').textContent = `Staffing for ${['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'][day]}`; $('planPeak').textContent = total ? `${guestsText(total)}, busiest at ${hr(r.indexOf(Math.max(...r)))}` : 'No guests recorded';
  $('plan').innerHTML = '<tr><th>Shift</th><th>Peak hour</th><th>Waiters</th></tr>' + [['Morning', 6, 11], ['Lunch', 11, 15], ['Afternoon', 15, 18], ['Dinner', 18, 24]].map(([n, x, y]) => { const m = Math.max(...r.slice(x, y)); return m ? `<tr><td>${n}</td><td>${guestsText(m)}</td><td>${Math.ceil(m / per)}</td></tr>` : ''; }).join('');
  $('ratioOut').textContent = per;
}
$('ratio').oninput = renderWeek;

/* ---------- navigation and clicks ---------- */
function show() {
  const [, name, code] = location.hash.split('/'), pages = ['floor', 'reports', 'setup', 'connect'];
  tab = pages.includes(name) ? name : 'floor'; hidePop(); scrollTo(0, 0);
  pages.forEach(t => $(t).hidden = t !== tab);
  document.querySelectorAll('.side nav a').forEach(a => a.hash === '#/' + tab ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  if (tab === 'reports') loadWeek(); if (tab === 'setup') pushState(); if (tab === 'connect') showLink(code || ''); if (data) render();
}
// Opened by the TableWatch app on the restaurant's PC.
async function showLink(code) {
  $('linkGo').hidden = true; $('linkMsg').textContent = '';
  try {
    const { name } = await api('/link/' + encodeURIComponent(code));
    $('linkText').textContent = `The PC "${name}" is asking to join ${$('rname').textContent}. Continue only if you just pressed Connect in the TableWatch app on that PC.`;
    $('linkGo').hidden = false;
    $('linkGo').onclick = async () => {
      $('linkGo').disabled = true;
      try { await api('/link/' + encodeURIComponent(code), 'POST'); $('linkText').textContent = 'Connected. Go back to the TableWatch app page to choose your cameras.'; $('linkGo').hidden = true; } catch (e) { $('linkMsg').textContent = e.message; }
      $('linkGo').disabled = false;
    };
  } catch (e) { $('linkText').textContent = e.message; }
}
addEventListener('hashchange', show);
document.addEventListener('click', async e => {
  const q = s => e.target.closest(s); let b;
  if (b = q('[data-do]')) { const t = tables().find(t => t.key === b.dataset.key); hidePop(); if (t) act(t, b.dataset.do); return; }
  if (q('#pop')) return;
  if (b = q('button[data-t]')) return showPop(b.dataset.t, b);
  hidePop();
  if (b = q('[data-cam]')) { camId = b.dataset.cam; render(); }
  else if (b = q('[data-edit]')) { if (!dirty || confirm('Leave without saving the tables on this camera?')) { pickCam(b.dataset.edit); $('zoneMsg').textContent = ''; render(); } }
  else if (b = q('[data-day]')) { day = +b.dataset.day; renderWeek(); }
  else if (b = q('[data-zdel]')) { zones.splice(+b.dataset.zdel, 1); dirty = true; cache.zoneList = null; say('zoneMsg', 'Not saved yet', true); drawEdit(); }
  else if (b = q('[data-party]')) { await api('/waitlist/' + b.dataset.party, 'DELETE').catch(() => {}); poll(); }
  else if (b = q('[data-uncon]')) { if (confirm('Remove this PC? Its cameras and marked tables are deleted too.')) { await api('/connectors/' + b.dataset.uncon, 'DELETE').catch(() => {}); poll(); } }
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') hidePop(); });
addEventListener('scroll', hidePop, { passive: true });
$('addParty').onsubmit = async e => { e.preventDefault(); const name = $('pName').value.trim(); if (!name) return; try { await api('/waitlist', 'POST', { name, size: +$('pSize').value }); e.target.reset(); poll(); } catch (x) { status(x.message, COL.seated); } };
$('signout').onclick = async () => { if (window.DEMO) return location.assign('/'); await pushRemove().catch(() => {}); await api('/logout', 'POST').catch(() => {}); location.replace('/'); };


$('demoNote').hidden = !window.DEMO; if (window.DEMO) $('signout').textContent = 'Leave demo';
api('/me').then(m => {
  $('rname').textContent = document.title = m.restaurant; $('email').textContent = m.email; $('waitMin').value = m.wait_minutes; $('cleanMin').value = m.clean_minutes;
  show(); return poll();
}).catch(() => {});
