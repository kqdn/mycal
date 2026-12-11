import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiFetch, apiUrl, browserTimezone, deleteAccount, googleSignInOptions, onSignedOut, setTokenSource } from './auth'

describe('apiUrl', () => {
  it('keeps the path on this origin locally, where Vite forwards /api', () => {
    expect(apiUrl('/api/check-ins', '')).toBe('/api/check-ins')
  })

  it('puts the hosted API in front, with or without a trailing slash', () => {
    expect(apiUrl('/api/check-ins', 'https://mycal-api.fly.dev')).toBe('https://mycal-api.fly.dev/api/check-ins')
    expect(apiUrl('/api/check-ins', 'https://mycal-api.fly.dev/')).toBe('https://mycal-api.fly.dev/api/check-ins')
  })
})

describe('googleSignInOptions', () => {
  it('asks Google for its account picker and comes back to this page', () => {
    expect(googleSignInOptions({ origin: 'http://192.0.2.1:5173', pathname: '/' })).toEqual({
      redirectTo: 'http://192.0.2.1:5173/',
      queryParams: { prompt: 'select_account' },
    })
  })
})

const respond = (status: number, body?: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

describe('apiFetch', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
    setTokenSource(async () => 'token-1')
  })

  afterEach(() => {
    setTokenSource(null)
    onSignedOut(null)
    vi.unstubAllGlobals()
  })

  const sentHeaders = () => fetchMock.mock.calls[0][1]?.headers as Record<string, string>

  it("sends the session's token and the browser's timezone, keeping the request's own headers", async () => {
    fetchMock.mockResolvedValue(respond(200, {}))
    await apiFetch('/api/items', { method: 'POST', headers: { 'Content-Type': 'application/json' } })
    expect(fetchMock.mock.calls[0][0]).toBe('/api/items')
    expect(fetchMock.mock.calls[0][1]?.method).toBe('POST')
    expect(sentHeaders()).toEqual({
      Authorization: 'Bearer token-1',
      'X-Timezone': browserTimezone(),
      'Content-Type': 'application/json',
    })
  })

  it('asks for the token on every request, so a renewed one is used', async () => {
    let token = 'old'
    setTokenSource(async () => token)
    fetchMock.mockImplementation(async () => respond(200, {}))
    await apiFetch('/api/frames')
    token = 'renewed'
    await apiFetch('/api/frames')
    const headers = fetchMock.mock.calls[1][1]?.headers as Record<string, string> | undefined
    expect(headers?.Authorization).toBe('Bearer renewed')
  })

  it('sends no Authorization header when signed out', async () => {
    setTokenSource(async () => null)
    fetchMock.mockResolvedValue(respond(200, {}))
    await apiFetch('/api/frames')
    expect(sentHeaders()).not.toHaveProperty('Authorization')
  })

  it("signs out on a 401 with the server's sentence, and still returns the response", async () => {
    const handler = vi.fn()
    onSignedOut(handler)
    fetchMock.mockResolvedValue(respond(401, { detail: 'This account was deleted. Sign in again to start a new one.' }))
    const response = await apiFetch('/api/frames')
    expect(handler).toHaveBeenCalledWith('This account was deleted. Sign in again to start a new one.')
    expect(response.status).toBe(401)
    expect(await response.json()).toEqual({ detail: 'This account was deleted. Sign in again to start a new one.' })
  })

  it("doesn't sign out on other failures", async () => {
    const handler = vi.fn()
    onSignedOut(handler)
    fetchMock.mockResolvedValue(respond(409, { detail: 'Accept or discard the proposed change first.' }))
    await apiFetch('/api/items')
    expect(handler).not.toHaveBeenCalled()
  })
})

describe('deleteAccount', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
    setTokenSource(async () => 'token-1')
  })

  afterEach(() => {
    setTokenSource(null)
    vi.unstubAllGlobals()
  })

  it('sends DELETE /api/account and resolves on 204', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await deleteAccount()
    expect(fetchMock.mock.calls[0][0]).toBe('/api/account')
    expect(fetchMock.mock.calls[0][1]?.method).toBe('DELETE')
  })

  it("throws the server's sentence when it refuses, so the confirm row can show it", async () => {
    fetchMock.mockResolvedValue(respond(502, { detail: "Your account couldn't be deleted right now. Nothing was removed; try again later." }))
    await expect(deleteAccount()).rejects.toThrow("Your account couldn't be deleted right now.")
  })

  it('resolves on a 401: the account is already gone, and apiFetch has signed out', async () => {
    fetchMock.mockResolvedValue(respond(401, { detail: 'This account was deleted. Sign in again to start a new one.' }))
    await expect(deleteAccount()).resolves.toBeUndefined()
  })
})
