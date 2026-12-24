import { useEffect, useRef, type ReactNode } from 'react'
import { STATUS } from '../format'
import type { Reason } from '../types'

const ICON: Record<string, string> = { out: '✕', doubtful: '!', questionable: '?', unknown: '?', probable: '~' }

/** Shown only when there is something to know. A plainly active player gets no badge. */
export function Status({ status }: { status: string }) {
  if (status === 'active' || status === 'available') return null
  return <span className={`status s-${status}`}><span aria-hidden="true">{ICON[status]}</span> {STATUS[status] ?? status}</span>
}

export const Reasons = ({ items }: { items: Reason[] }) =>
  <ul className="reasons">{items.map((r) => <li key={r.code}>{r.text}</li>)}</ul>

export function Notice({ tone = 'info', title, children }: { tone?: 'info' | 'warn' | 'bad'; title?: string; children: ReactNode }) {
  return <div className={`notice ${tone}`} role={tone === 'bad' ? 'alert' : undefined}>{title && <strong>{title}</strong>}<div>{children}</div></div>
}

/** Side panel on desktop, full screen on phones. Native dialog handles focus and Escape. */
export function Panel({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current
    if (d && !d.open) d.showModal()
    document.body.classList.add('locked')
    return () => document.body.classList.remove('locked')
  }, [])
  return (
    <dialog ref={ref} className="panel" aria-label={label} onClose={onClose} onClick={(e) => { if (e.target === ref.current) ref.current?.close() }}>
      <div className="panel-body">
        <button className="close" onClick={() => ref.current?.close()}>Close</button>
        {children}
      </div>
    </dialog>
  )
}
