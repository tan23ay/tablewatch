// Sample restaurant for /app.html?demo. Answers the same calls as the real API, in this browser only.
window.DEMO = new URLSearchParams(location.search).has('demo') && (() => {
  const t0 = Date.now() / 1000, T = [
    // name, x, y, seats, round, state, guests, minutes ago, attended
    ['Table 1', 150, 150, 4, 0, 'seated', 3, 6.4, 0], ['Table 2', 360, 150, 4, 0, 'free'], ['Table 3', 570, 150, 4, 0, 'seated', 4, 31, 1], ['Table 4', 780, 150, 2, 1, 'seated', 2, 12.5, 1],
    ['Table 5', 150, 350, 6, 0, 'free'], ['Table 6', 380, 350, 4, 1, 'dirty', 0, 4.2, 0], ['Table 7', 590, 350, 4, 1, 'seated', 3, 2.1, 0], ['Table 8', 800, 350, 4, 0, 'free'],
  ];
  const W = 960, H = 500, half = t => t[3] === 6 ? [70, 32] : t[3] === 2 ? [30, 30] : [38, 38];
  const chair = (x, y) => `<rect x="${x - 13}" y="${y - 13}" width="26" height="26" rx="5" fill="#fff" stroke="#9aa6a0" stroke-width="2"/>`;
  const plan = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}"><rect width="${W}" height="${H}" fill="#eef1ef"/>
    <path d="M455 476H24V24H936V476H515" fill="none" stroke="#5b6762" stroke-width="7"/><path d="M455 476A60 60 0 0 1 515 416V476" fill="none" stroke="#9aa6a0" stroke-width="2"/>
    ${T.map(t => { const [, x, y, seats, round] = t, [w, h] = half(t);
      const seatsAt = seats === 6 ? [-44, 0, 44].flatMap(d => [[d, -h - 16], [d, h + 16]]) : seats === 2 ? [[-w - 16, 0], [w + 16, 0]] : [[-w - 16, 0], [w + 16, 0], [0, -h - 16], [0, h + 16]];
      return seatsAt.map(([a, b]) => chair(x + a, y + b)).join('') + (round ? `<circle cx="${x}" cy="${y}" r="${w}" fill="#dfe5e1" stroke="#5b6762" stroke-width="2"/>` : `<rect x="${x - w}" y="${y - h}" width="${w * 2}" height="${h * 2}" rx="4" fill="#dfe5e1" stroke="#5b6762" stroke-width="2"/>`); }).join('')}
    <text x="478" y="496" font-family="sans-serif" font-size="14" text-anchor="middle" fill="#5b6762">Entrance</text></svg>`;
  const zones = T.map((t, i) => { const [w, h] = half(t).map(v => v + 36), [x, y] = [t[1], t[2]]; return { id: 't' + i, name: t[0], kind: 'table', seats: t[3], points: [[x - w, y - h], [x + w, y - h], [x + w, y + h], [x - w, y + h]].map(([a, b]) => [a / W, b / H]) }; });
  const tables = Object.fromEntries(T.map((t, i) => ['t' + i, { state: t[5], guests: t[6] || 0, since: t0 - (t[7] || 0) * 60, attended: !!t[8] }]));
  const cam = { id: 'cam', connector_id: 'pc', name: 'Main dining room', zones, picture: 'data:image/svg+xml,' + encodeURIComponent(plan) };
  const me = { restaurant: 'Sample Restaurant', email: '', wait_minutes: 5, clean_minutes: 3 };
  let waitlist = [{ id: 'a', name: 'Mehta', size: 4, at: t0 - 300 }, { id: 'b', name: 'Sen', size: 2, at: t0 - 120 }], n = 0;
  const shape = [14, 38, 56, 44, 20, 14, 18, 36, 68, 86, 70, 34], level = [.62, .66, .72, .8, 1.12, 1.3, 1.16];
  const hours = level.flatMap((l, d) => shape.map((v, h) => ({ weekday: d, hour: h + 11, guests: Math.round(v * l * (1 + ((d * 7 + h * 5) % 9 - 4) / 45)) })));
  return {
    api(path, method, body) {
      const now = Date.now() / 1000, act = path.match(/tables\/(\w+)\/action/);
      if (path === '/me') return me;
      if (path === '/week') return { hours, parties: 812, guests: hours.reduce((a, r) => a + r.guests, 0), stay: 2880, waited: 174 };
      if (path === '/settings') return Object.assign(me, body);
      if (act) { const s = tables[act[1]]; ({ attended: () => s.attended = true, cleaned: () => Object.assign(s, { state: 'free', guests: 0, since: now }), clear: () => Object.assign(s, { state: 'free', guests: 0, since: now }), left: () => Object.assign(s, { state: 'dirty', guests: 0, since: now }) })[body.action](); return {}; }
      if (path === '/waitlist') return waitlist.push({ id: 'n' + n++, ...body, at: now }), {};
      if (path.startsWith('/waitlist/')) return waitlist = waitlist.filter(p => p.id !== path.slice(10)), {};
      if (path.endsWith('/zones')) { cam.zones = body.zones; body.zones.forEach(z => tables[z.id] ||= { state: 'free', guests: 0, since: now, attended: false }); return {}; }
      if (path !== '/live') throw new Error('Not available in the demonstration.');
      for (const s of Object.values(tables)) s.alert = s.state === 'seated' ? !s.attended && now - s.since > me.wait_minutes * 60 : s.state === 'dirty' && now - s.since > me.clean_minutes * 60;
      return structuredClone({ now, connectors: [{ id: 'pc', name: 'Front desk PC', last_seen: now }], waitlist, stay: 2880, ...me, cameras: [{ ...cam, live: true, frame_at: now, state: { online: true, queue: null, found: [], tables } }] });
    },
  };
})();
