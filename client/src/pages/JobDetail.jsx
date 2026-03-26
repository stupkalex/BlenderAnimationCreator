import { useState, useEffect } from 'react'
import { ArrowLeft, Clock, Coins, DollarSign, Download, Square } from 'lucide-react'
import PipelineStages from '../components/PipelineStages'
import LogViewer from '../components/LogViewer'
import RenderGrid from '../components/RenderGrid'

const TABS = [
  { key: 'pipeline', label: 'Pipeline' },
  { key: 'log',      label: 'Log' },
  { key: 'renders',  label: 'Renders' },
]

const STATE_BADGE = {
  queued:    'bg-yellow-500/10 text-yellow-400',
  running:   'bg-blue-500/10 text-blue-400',
  done:      'bg-green-500/10 text-green-400',
  escalated: 'bg-red-500/10 text-red-400',
  cancelled: 'bg-gray-500/10 text-gray-400',
}

function elapsed(job) {
  if (!job.started_at) return '—'
  const end = job.finished_at ?? (Date.now() / 1000)
  const secs = Math.floor(end - job.started_at)
  if (secs < 60) return `${secs}s`
  const m = Math.floor(secs / 60)
  const s = secs % 60
  return `${m}m ${s}s`
}

export default function JobDetail({ jobId, jobs, onBack, onCancel, fetchJobDetail }) {
  const [tab, setTab] = useState('pipeline')
  const [detail, setDetail] = useState(null)

  // Find live job from store for realtime fields
  const liveJob = jobs.find(j => j.job_id === jobId)

  useEffect(() => {
    fetchJobDetail(jobId).then(setDetail).catch(console.error)
  }, [jobId, fetchJobDetail])

  // Merge: liveJob for status/pipeline, detail for log/renders
  const job = detail ? { ...detail, ...liveJob } : liveJob
  if (!job) return (
    <div className="flex items-center justify-center h-full text-gray-500">Loading…</div>
  )

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="px-6 py-4 border-b border-gray-800">
        <button
          onClick={onBack}
          className="flex items-center gap-2 text-sm text-gray-400 hover:text-gray-200 mb-3 transition-colors"
        >
          <ArrowLeft size={15} /> Back to Dashboard
        </button>

        <div className="flex items-start justify-between gap-4">
          <div>
            <h1 className="text-base font-semibold text-gray-100 capitalize">
              {job.exercise?.replace(/_/g, ' ')} — {job.variant}
            </h1>
            <div className="flex items-center gap-3 mt-1.5 flex-wrap">
              <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${STATE_BADGE[job.state] ?? ''}`}>
                {job.state === 'running' && (
                  <span className="inline-block w-1.5 h-1.5 rounded-full bg-current pulse-dot mr-1" />
                )}
                {job.state}
              </span>
              <span className="text-xs text-gray-500 font-mono">{job.job_id}</span>
            </div>
          </div>

          {job.state === 'running' && (
            <button
              onClick={() => onCancel(job.job_id)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-red-500/30 text-red-400 hover:bg-red-500/10 text-sm transition-colors shrink-0"
            >
              <Square size={13} /> Cancel
            </button>
          )}
        </div>

        {/* Stats row */}
        <div className="flex gap-4 mt-3 text-xs text-gray-500">
          <span className="flex items-center gap-1">
            <Clock size={11} /> {elapsed(job)}
          </span>
          <span className="flex items-center gap-1">
            <Coins size={11} /> {((job.tokens_used ?? 0) / 1000).toFixed(1)}K tokens
          </span>
          {job.cost_usd > 0 && (
            <span className="flex items-center gap-1">
              <DollarSign size={11} /> ${job.cost_usd.toFixed(3)}
            </span>
          )}
        </div>

        {/* Export links */}
        {job.state === 'done' && job.export_urls && Object.keys(job.export_urls).length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {Object.entries(job.export_urls).map(([name, path]) => (
              <a
                key={name}
                href={`/api/files/${path}`}
                download
                className="flex items-center gap-1.5 px-3 py-1.5 bg-green-500/10 border border-green-500/20 text-green-400 rounded-lg text-xs hover:bg-green-500/20 transition-colors"
              >
                <Download size={11} />
                {name.replace(/_/g, ' ')}
              </a>
            ))}
          </div>
        )}

        {job.error && (
          <div className="mt-3 px-3 py-2 bg-red-500/10 border border-red-500/20 rounded-lg text-xs text-red-400">
            {job.error}
          </div>
        )}
      </div>

      {/* Tabs */}
      <div className="px-6 flex gap-1 border-b border-gray-800">
        {TABS.map(t => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`px-3 py-2.5 text-xs font-medium border-b-2 transition-colors ${
              tab === t.key
                ? 'border-blue-500 text-blue-400'
                : 'border-transparent text-gray-500 hover:text-gray-300'
            }`}
          >
            {t.label}
            {t.key === 'log' && detail?.log?.length > 0 && (
              <span className="ml-1.5 text-gray-600">{detail.log.length}</span>
            )}
            {t.key === 'renders' && detail?.renders?.length > 0 && (
              <span className="ml-1.5 text-gray-600">{detail.renders.length}</span>
            )}
          </button>
        ))}
      </div>

      {/* Tab content */}
      <div className="flex-1 overflow-y-auto">
        {tab === 'pipeline' && (
          <div className="px-4 py-4">
            <PipelineStages job={job} />
          </div>
        )}
        {tab === 'log' && (
          <div className="px-2 py-4">
            <LogViewer events={detail?.log ?? []} />
          </div>
        )}
        {tab === 'renders' && (
          <div className="px-4 py-4">
            <RenderGrid renders={detail?.renders ?? []} />
          </div>
        )}
      </div>
    </div>
  )
}
