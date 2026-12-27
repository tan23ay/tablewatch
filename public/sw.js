// Shows alerts even when the site is closed.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('push', e => {
  const m = e.data ? e.data.json() : { title: 'TableWatch' };
  e.waitUntil(self.registration.showNotification(m.title, { body: m.body, tag: m.tag, renotify: true, icon: '/icons/192.png', vibrate: [200, 100, 200] }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then(all => {
    const open = all.find(c => new URL(c.url).pathname.startsWith('/app'));
    return open ? open.focus() : self.clients.openWindow('/app.html');
  }));
});
