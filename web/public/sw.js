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
  // A subtask's session (Part B) gets two buttons where the platform shows them (not iOS: there a tap
  // opens the check-in, which has "Finished the whole subtask"). The page does the work: this worker has
  // no sign-in, so a button only opens the check-in's link with `do=` (checkInLink.ts).
  if (data.subtask) {
    options.actions = [
      { action: 'done', title: 'Done' },
      { action: 'finish', title: 'Finished the whole subtask' },
    ]
  }
  event.waitUntil(self.registration.showNotification(data.title || 'MyCal', options))
})

// Where a tapped link waits for the page (checkInLink.ts, takeTappedCheckInLink). Cache Storage, since the
// installed app's page and this worker share it. Must match TAPPED_CACHE and TAPPED_KEY there.
const TAPPED_CACHE = 'mycal-tapped'
const TAPPED_KEY = '/tapped-link'

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = new URL(event.notification.data?.url || '/', self.location.origin)
  if (event.action === 'done' || event.action === 'finish') target.searchParams.set('do', event.action)
  const url = target.href
  event.waitUntil(
    // First keep the link where the page looks each time it comes to the front: on iOS the address
    // given to openWindow and the message below can both be lost (a suspended window isn't listed, so
    // openWindow just brings the app forward as it was; the sign-in screen doesn't listen).
    storeTapped(url)
      .catch(() => {})
      .then(() => self.clients.matchAll({ type: 'window', includeUncontrolled: true }))
      .then((windows) => {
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

function storeTapped(url) {
  const body = JSON.stringify({ url, at: Date.now() })
  return self.caches.open(TAPPED_CACHE).then((cache) => cache.put(TAPPED_KEY, new Response(body)))
}
