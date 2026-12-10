import { useEffect, useState } from 'react'
import { currentSubscription, isStandalone, pushSupported, subscribe } from './push'

type State =
  | { kind: 'hidden' }
  | { kind: 'offer' }
  | { kind: 'working' }
  | { kind: 'subscribed'; json: string; copied: boolean }
  | { kind: 'failed'; message: string }

/**
 * Milestone 11 step a (the notifications spike): in the installed app, before it has a push
 * subscription, offer to turn notifications on, then show the subscription to copy to the sender
 * script (solver/scripts/send_push.py). Replaced by real subscriptions in step e.
 */
export function PushSpike() {
  const [state, setState] = useState<State>({ kind: 'hidden' })

  useEffect(() => {
    if (!isStandalone() || !pushSupported()) return
    let live = true
    currentSubscription()
      .then((existing) => {
        if (live && existing === null) setState({ kind: 'offer' })
      })
      .catch((error: unknown) => {
        if (live) setState({ kind: 'failed', message: String(error) })
      })
    return () => {
      live = false
    }
  }, [])

  if (state.kind === 'hidden') return null

  async function enable() {
    setState({ kind: 'working' })
    try {
      const subscription = await subscribe()
      setState({ kind: 'subscribed', json: JSON.stringify(subscription.toJSON()), copied: false })
    } catch (error) {
      setState({ kind: 'failed', message: error instanceof Error ? error.message : String(error) })
    }
  }

  async function copy(json: string) {
    await navigator.clipboard.writeText(json)
    setState({ kind: 'subscribed', json, copied: true })
  }

  return (
    <section className="banner push-spike" aria-labelledby="push-spike-title">
      <div className="push-spike-text">
        <p className="banner-title" id="push-spike-title">
          {state.kind === 'subscribed' ? 'Notifications are on' : 'Check-in notifications'}
        </p>
        {state.kind === 'subscribed' ? (
          <>
            <p className="banner-body">Copy this subscription to the sender script.</p>
            <textarea className="push-spike-json" readOnly value={state.json} rows={4} aria-label="Push subscription" />
          </>
        ) : state.kind === 'failed' ? (
          <p className="banner-body">{state.message}</p>
        ) : (
          <p className="banner-body">Get a notification when a session ends, so you can check in.</p>
        )}
      </div>
      {state.kind === 'subscribed' ? (
        <button type="button" className="secondary-button" onClick={() => void copy(state.json)}>
          {state.copied ? 'Copied' : 'Copy'}
        </button>
      ) : (
        <button
          type="button"
          className="primary-button"
          onClick={() => void enable()}
          disabled={state.kind === 'working'}
        >
          {state.kind === 'failed' ? 'Try again' : 'Enable notifications'}
        </button>
      )}
    </section>
  )
}
