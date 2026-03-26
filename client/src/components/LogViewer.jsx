import { useEffect, useRef } from 'react'

const TYPE_STYLES = {
  status_change:  'text-blue-400',
  verify_result:  'text-yellow-400',
  render_ready:   'text-green-400',
  agent_response: 'text-purple-400',
  measurements:   'text-cyan-400',
  done:           'text-green-300',
  escalated:      'text-red-400',
  heartbeat:      'text-gray-600',
  log:            'text-gray-400',
}

function formatEvent(ev) {
  const d = ev.data ?? {}
  switch (ev.type) {
    case 'status_change':
      return `${d.from_status ?? d.from} → ${d.to_status ?? d.to}${d.phase ? ` [${d.phase}]` : ''}`
    case 'verify_result':
      return `passed=${d.passed} score=${d.score} phase=${d.phase}`
    case 'render_ready':
      return `${d.urls?.length ?? 0} renders — phase=${d.phase}`
    case 'agent_response':
      return `${d.agent} (${d.model}) ${d.tokens ? `${d.tokens} tokens` : ''}`
    case 'done':
      return `Pipeline done — score=${d.final_score ?? '?'} cost=$${d.total_cost?.toFixed(3) ?? '?'}`
    case 'escalated':
      return `${d.reason}: ${d.detail}`
    case 'heartbeat':
      return `${d.tokens_used} tokens / ${d.elapsed_sec?.toFixed(0)}s / $${d.cost?.toFixed(3)}`
    case 'log':
      return d.message ?? JSON.stringify(d)
    default:
      return JSON.stringify(d).slice(0, 120)
  }
}

function formatTime(ts) {
  const d = new Date(ts * 1000)
  return d.toLocaleTimeString('en-GB', { hour12: false })
}

export default function LogViewer({ events, autoScroll = true }) {
  const bottomRef = useRef(null)

  useEffect(() => {
    if (autoScroll) {
      bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [events?.length, autoScroll])

  if (!events?.length) {
    return <p className="text-sm text-gray-500 text-center py-8">No events yet</p>
  }

  return (
    <div className="space-y-0.5 font-mono text-xs">
      {events.map((ev, i) => (
        <div key={i} className="flex gap-2 px-2 py-1 rounded hover:bg-gray-800/50 group">
          <span className="text-gray-600 shrink-0 w-18">{formatTime(ev.ts)}</span>
          <span className={`shrink-0 w-28 ${TYPE_STYLES[ev.type] ?? 'text-gray-400'}`}>
            {ev.type}
          </span>
          <span className="text-gray-400 truncate group-hover:whitespace-normal break-all">
            {formatEvent(ev)}
          </span>
        </div>
      ))}
      <div ref={bottomRef} />
    </div>
  )
}
