import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setTokenSource } from './auth'
import {
  bannerDismissed,
  base64UrlToBytes,
  closeSettledNotifications,
  dismissBanner,
  saveSubscription,
  subscriptionBody,
  syncStep,
  turnOffNotifications,
  type KeyValue,
} from './push'

describe('base64UrlToBytes', () => {
  it('decodes base64url without padding', () => {
    // "-_8" is base64url for 0xFB 0xFF (base64 "+/8=")
    expect(Array.from(base64UrlToBytes('-_8'))).toEqual([0xfb, 0xff])
  })

  it('decodes a padded length', () => {
    expect(Array.from(base64UrlToBytes('AQID'))).toEqual([1, 2, 3])
  })
})

/** A stand-in for localStorage. */
function memory(): KeyValue & { data: Map<string, string> } {
  const data = new Map<string, string>()
  return {
    data,
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => void data.set(key, value),
    removeItem: (key) => void data.delete(key),
  }
}

const SUBSCRIPTION: PushSubscriptionJSON = {
  endpoint: 'https://web.push.apple.com/abc',
  expirationTime: null,
  keys: { p256dh: 'BNcR', auth: 'tBHI' },
}

describe('subscriptionBody', () => {
  it('keeps the endpoint and both keys, nothing else', () => {
    expect(subscriptionBody(SUBSCRIPTION)).toEqual({
      endpoint: 'https://web.push.apple.com/abc',
      keys: { p256dh: 'BNcR', auth: 'tBHI' },
    })
  })

  it('refuses a subscription without keys', () => {
    expect(() => subscriptionBody({ endpoint: 'https://web.push.apple.com/abc' })).toThrow('no keys')
  })
})

describe('syncStep', () => {
  const base = { allowed: true, subscribed: true, savedFor: 'alice', userId: 'alice' }

  it('saves again for the same user', () => {
    expect(syncStep(base)).toBe('save again')
  })

  it('replaces a subscription saved for someone else, or never saved', () => {
    expect(syncStep({ ...base, userId: 'bob' })).toBe('replace')
    expect(syncStep({ ...base, savedFor: null })).toBe('replace')
  })

  it('does nothing without permission or a subscription', () => {
    expect(syncStep({ ...base, allowed: false })).toBe('nothing')
    expect(syncStep({ ...base, subscribed: false })).toBe('nothing')
  })
})

describe('saveSubscription', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
    setTokenSource(async () => 'token-1')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    setTokenSource(null)
  })

  it('PUTs the endpoint and keys, then remembers the user', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    const kv = memory()
    await saveSubscription(SUBSCRIPTION, 'alice', kv)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/push-subscription')
    expect(init?.method).toBe('PUT')
    expect(JSON.parse(init?.body as string)).toEqual(subscriptionBody(SUBSCRIPTION))
    expect(kv.data.get('mycal.push.savedFor')).toBe('alice')
  })

  it("throws the server's sentence and remembers nothing when refused", async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ detail: 'Not a push service.' }), { status: 422 }))
    const kv = memory()
    await expect(saveSubscription(SUBSCRIPTION, 'alice', kv)).rejects.toThrow('Not a push service.')
    expect(kv.data.size).toBe(0)
  })
})

describe('turnOffNotifications', () => {
  const fetchMock = vi.fn<typeof fetch>()
  const unsubscribe = vi.fn(async () => true)

  beforeEach(() => {
    fetchMock.mockReset()
    unsubscribe.mockClear()
    const subscription = { endpoint: SUBSCRIPTION.endpoint, unsubscribe }
    const registration = { pushManager: { getSubscription: async () => subscription } }
    vi.stubGlobal('fetch', fetchMock)
    vi.stubGlobal('navigator', { serviceWorker: { register: async () => registration } })
    vi.stubGlobal('window', { PushManager: class {}, Notification: class {} })
    setTokenSource(async () => 'token-1')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    setTokenSource(null)
  })

  it('forgets the endpoint on the server, then unsubscribes', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    const kv = memory()
    kv.setItem('mycal.push.savedFor', 'alice')
    await turnOffNotifications({}, kv)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/push-subscription')
    expect(init?.method).toBe('DELETE')
    expect(JSON.parse(init?.body as string)).toEqual({ endpoint: SUBSCRIPTION.endpoint })
    expect(unsubscribe).toHaveBeenCalledOnce()
    expect(kv.data.size).toBe(0)
  })

  it('still unsubscribes when the server refuses', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ detail: 'Down.' }), { status: 500 }))
    await turnOffNotifications({}, memory())
    expect(unsubscribe).toHaveBeenCalledOnce()
  })

  it('still unsubscribes when the server can\'t be reached', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    await turnOffNotifications({}, memory())
    expect(unsubscribe).toHaveBeenCalledOnce()
  })

  it('only unsubscribes after Delete account, which already removed the row', async () => {
    await turnOffNotifications({ tellServer: false }, memory())
    expect(fetchMock).not.toHaveBeenCalled()
    expect(unsubscribe).toHaveBeenCalledOnce()
  })
})

describe('the banner', () => {
  it('stays hidden after Not now', () => {
    const kv = memory()
    expect(bannerDismissed(kv)).toBe(false)
    dismissBanner(kv)
    expect(bannerDismissed(kv)).toBe(true)
  })
})

describe('closeSettledNotifications', () => {
  const shown = (tag: string) => ({ tag, close: vi.fn() })

  it("closes check-in notifications whose session no longer waits, and nothing else", async () => {
    const waiting = shown('check-in-a')
    const settled = shown('check-in-b')
    const other = shown('mycal-test')
    expect(await closeSettledNotifications(new Set(['a']), async () => [waiting, settled, other])).toBe(1)
    expect(settled.close).toHaveBeenCalled()
    expect(waiting.close).not.toHaveBeenCalled()
    expect(other.close).not.toHaveBeenCalled()
  })

  it("closes nothing when the notifications can't be read", async () => {
    expect(await closeSettledNotifications(new Set(), () => Promise.reject(new Error('no worker')))).toBe(0)
  })
})
