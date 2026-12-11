// MyCal service worker (Milestone 11 steps a and e). Push and notificationclick only:
// no fetch handler and no caching, so the app always loads from the network.

// A new version takes over right away instead of waiting for every window to close.
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

self.addEventListener('push', (event) => {
  let data = {}
  try {
    data = event.data ? event.data.json() : {}
  } catch {
    data = { body: event.data ? event.data.text() : '' }
  }
  // Always show a notification: iOS can revoke the subscription after a push that shows nothing.
  // A check-in's tag is its session, so the same session never shows twice on a device (Milestone 11e).
  const options = {
    body: data.body || '',
    icon: '/icons/icon-192.png',
    data: { url: data.url || '/', sentAt: data.sentAt || null },
  }
  if (data.tag) options.tag = data.tag
  event.waitUntil(self.registration.showNotification(data.title || 'MyCal', options))
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const url = new URL(event.notification.data?.url || '/', self.location.origin).href
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windows) => {
      const open = windows.find((w) => w.url.startsWith(self.location.origin))
      if (open) {
        // iOS has no WindowClient.navigate, so the page goes there itself (push.ts, listenForOpen).
        open.postMessage({ type: 'open', url })
        return open.focus()
      }
      return self.clients.openWindow(url)
    }),
  )
})
