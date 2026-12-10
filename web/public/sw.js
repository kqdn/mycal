// MyCal service worker (Milestone 11 step a). Push and notificationclick only:
// no fetch handler and no caching, so the app always loads from the network.

self.addEventListener('push', (event) => {
  let data = {}
  try {
    data = event.data ? event.data.json() : {}
  } catch {
    data = { body: event.data ? event.data.text() : '' }
  }
  // Always show a notification: iOS can revoke the subscription after a push that shows nothing.
  event.waitUntil(
    self.registration.showNotification(data.title || 'MyCal', {
      body: data.body || '',
      icon: '/icons/icon-192.png',
      data: { url: data.url || '/', sentAt: data.sentAt || null },
    }),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const url = new URL(event.notification.data?.url || '/', self.location.origin).href
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windows) => {
      const open = windows.find((w) => w.url.startsWith(self.location.origin))
      if (open) return open.focus().then((w) => (w && 'navigate' in w ? w.navigate(url) : w))
      return self.clients.openWindow(url)
    }),
  )
})
