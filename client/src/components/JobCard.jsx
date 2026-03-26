import { Play, Square, Trash2, ChevronRight, Clock, Coins } from 'lucide-react'

const STATE_STYLES = {
  queued:    { bg: 'bg-yellow-500/10', text: 'text-yellow-400', label: 'Queued' },
  running:   { bg: 'bg-blue-500/10',   text: 'text-blue-400',   label: 'Running' },
  done:      { bg: 'bg-green-500/10',  text: 'text-green-400',  label: 'Done' },
  escalated: { bg: 'bg-red-500/10',    text: 'text-red-400',    label: 'Escalated' },
  cancelled: { bg: 'bg-gray-500/10',   text: 'text-gray-400',   label: 'Cancelled' },
}

const PIPELINE_STAGES = [
  'INIT', 'SPEC_WRITING', 'POSING', 'VERIFYING',
  'RENDERING', 'REVIEWING', 'ANIMATING', 'ANIM_VERIFYING',
  'FINAL_REVIEW', 'EXPORTING', 'DONE',
]

function elapsed(job) {
  if (!job.started_at) return null
  const end = job.finished_at ?? (Date.now() / 1000)
  const secs = Math.floor(end - job.started_at)
  if (secs < 60) return `${secs}s`
  return `${Math.floor(secs / 60)}m ${secs % 60}s`
}

function ProgressBar({ status, state }) {
  if (state === 'queued') return null
  const idx = PIPELINE_STAGES.indexOf(status)
  const pct = idx === -1 ? 0 : Math.round((idx / (PIPELINE_STAGES.length - 1)) * 100)
  const color = state === 'escalated' ? 'bg-red-500' : state === 'done' ? 'bg-green-500' : 'bg-blue-500'
  return (
    <div className="h-1 bg-gray-700/50 rounded-full mt-3 overflow-hidden">
      <div className={`h-full ${color} rounded-full transition-all duration-700`} style={{ width: `${pct}%` }} />
    </div>
  )
}

export default function JobCard({ job, onSelect, onCancel, onDelete }) {
  const style = STATE_STYLES[job.state] ?? STATE_STYLES.queued
  const e = elapsed(job)

  return (
    <div
      className="bg-gray-800/60 border border-gray-700/50 rounded-xl p-4 cursor-pointer hover:border-gray-600 transition-colors fade-in"
      onClick={() => onSelect(job.job_id)}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-medium text-gray-100 capitalize">
              {job.exercise.replace(/_/g, ' ')}
            </span>
            <span className="text-gray-500">·</span>
            <span className="text-gray-400 capitalize">{job.variant}</span>
            <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${style.bg} ${style.text}`}>
              {job.state === 'running' && (
                <span className="inline-block w-1.5 h-1.5 rounded-full bg-current pulse-dot mr-1" />
              )}
              {style.label}
            </span>
          </div>

          <div className="mt-1.5 text-xs text-gray-500 font-mono">
            {job.pipeline_status}
            {job.current_phase ? ` · ${job.current_phase}` : ''}
            {job.iteration > 0 ? ` · iter ${job.iteration}` : ''}
          </div>

          <div className="mt-2 flex items-center gap-4 text-xs text-gray-500">
            {e && (
              <span className="flex items-center gap-1">
                <Clock size={11} /> {e}
              </span>
            )}
            {job.tokens_used > 0 && (
              <span className="flex items-center gap-1">
                <Coins size={11} /> {(job.tokens_used / 1000).toFixed(1)}K tok
              </span>
            )}
            {job.cost_usd > 0 && (
              <span className="text-gray-500">${job.cost_usd.toFixed(3)}</span>
            )}
          </div>

          {job.error && (
            <p className="mt-2 text-xs text-red-400 truncate">{job.error}</p>
          )}

          <ProgressBar status={job.pipeline_status} state={job.state} />
        </div>

        <div className="flex items-center gap-1 shrink-0">
          {job.state === 'running' && (
            <button
              className="p-1.5 rounded-lg text-gray-400 hover:text-red-400 hover:bg-red-500/10 transition-colors"
              onClick={e => { e.stopPropagation(); onCancel(job.job_id) }}
              title="Cancel"
            >
              <Square size={14} />
            </button>
          )}
          {['done', 'escalated', 'cancelled'].includes(job.state) && (
            <button
              className="p-1.5 rounded-lg text-gray-400 hover:text-red-400 hover:bg-red-500/10 transition-colors"
              onClick={e => { e.stopPropagation(); onDelete(job.job_id) }}
              title="Delete"
            >
              <Trash2 size={14} />
            </button>
          )}
          <ChevronRight size={16} className="text-gray-600" />
        </div>
      </div>
    </div>
  )
}
