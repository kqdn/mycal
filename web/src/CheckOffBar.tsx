import { useEffect, useState } from 'react'
import type { CheckOff } from './api'
import { freedText, pullQuestion } from './checkOff'

const TOAST_MS = 8000

/**
 * Right after a check-off (Part B, web/DESIGN.md "Checking off"): "Marked Write tests done · Undo" for about
 * 8 seconds, and when it freed time, "That frees up 1h on Sat at 2:00pm. Move your next Build session into
 * it?" with Move it there and Keep it free (or just OK). It stays until answered; nothing moves unless asked.
 */
export function CheckOffBar({
  checkOff,
  busy,
  error,
  onUndo,
  onPull,
  onClose,
}: {
  checkOff: CheckOff
  busy: 'undo' | 'pull' | null
  error: string | null
  onUndo: () => void
  onPull: () => void
  onClose: () => void
}) {
  const [asking, setAsking] = useState(checkOff.freed !== null)

  // The toast alone fades after a while; a freed-time question waits for an answer.
  useEffect(() => {
    if (asking || busy || error) return
    const id = window.setTimeout(onClose, TOAST_MS)
    return () => window.clearTimeout(id)
  }, [asking, busy, error, onClose])

  return (
    <div className="check-off-bar" role="status" aria-live="polite">
      {checkOff.undo && (
        <div className="check-off-row">
          <span className="check-off-text">{checkOff.undo}</span>
          <button type="button" className="text-button" disabled={busy !== null} onClick={onUndo}>
            {busy === 'undo' ? 'Undoing...' : 'Undo'}
          </button>
          <button type="button" className="banner-close" aria-label="Dismiss" onClick={onClose}>
            ×
          </button>
        </div>
      )}
      {asking && checkOff.freed && (
        <div className="check-off-question">
          <p className="check-off-text">
            {freedText(checkOff.freed, checkOff.timezone)}
            {pullQuestion(checkOff.freed) && ` ${pullQuestion(checkOff.freed)}`}
          </p>
          <div className="check-off-actions">
            {checkOff.freed.pull && (
              <button type="button" className="secondary-button" disabled={busy !== null} onClick={onPull}>
                {busy === 'pull' ? 'Moving...' : 'Move it there'}
              </button>
            )}
            <button type="button" className="secondary-button" disabled={busy !== null} onClick={() => setAsking(false)}>
              {checkOff.freed.pull ? 'Keep it free' : 'OK'}
            </button>
          </div>
        </div>
      )}
      {error && <p className="field-error">{error}</p>}
    </div>
  )
}
