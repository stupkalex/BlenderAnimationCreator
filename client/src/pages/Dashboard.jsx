import { useState } from 'react'
import { Plus, RefreshCw } from 'lucide-react'
import JobCard from '../components/JobCard'
import NewAnimationDialog from '../components/NewAnimationDialog'

const FILTERS = [
  { key: 'all',     label: 'All' },
  { key: 'running', label: 'Running' },
  { key: 'queued',  label: 'Queued' },
  { key: 'done',    label: 'Done' },
  { key: 'escalated', label: 'Failed' },
]

export default function Dashboard({ jobs, loading, onSelect, onCreate, onCancel, onDelete, onRefresh }) {
  const [showNew, setShowNew] = useState(false)
  const [filter, setFilter] = useState('all')

  const filtered = filter === 'all'
    ? jobs
    : jobs.filter(j => j.state === filter)

  const active = jobs.filter(j => j.state === 'running').length
  const queued = jobs.filter(j => j.state === 'queued').length

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="px-6 py-4 border-b border-gray-800 flex items-center justify-between">
        <div>
          <h1 className="text-base font-semibold text-gray-100">Job Dashboard</h1>
          <p className="text-xs text-gray-500 mt-0.5">
            {active > 0 ? `${active} running` : 'No active jobs'}
            {queued > 0 ? `, ${queued} queued` : ''}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={onRefresh}
            className="p-2 rounded-lg text-gray-400 hover:text-gray-200 hover:bg-gray-800 transition-colors"
            title="Refresh"
          >
            <RefreshCw size={15} />
          </button>
          <button
            onClick={() => setShowNew(true)}
            className="flex items-center gap-2 px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-sm font-medium rounded-lg transition-colors"
          >
            <Plus size={15} />
            New Animation
          </button>
        </div>
      </div>

      {/* Filter tabs */}
      <div className="px-6 pt-3 flex gap-1 border-b border-gray-800 pb-0">
        {FILTERS.map(f => (
          <button
            key={f.key}
            onClick={() => setFilter(f.key)}
            className={`px-3 py-1.5 text-xs font-medium rounded-t-lg border-b-2 transition-colors ${
              filter === f.key
                ? 'border-blue-500 text-blue-400'
                : 'border-transparent text-gray-500 hover:text-gray-300'
            }`}
          >
            {f.label}
            {f.key !== 'all' && (
              <span className="ml-1.5 text-gray-600">
                {jobs.filter(j => j.state === f.key).length || ''}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* Job list */}
      <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3">
        {loading && (
          <div className="text-center py-16 text-gray-500 text-sm">Loading…</div>
        )}
        {!loading && filtered.length === 0 && (
          <div className="text-center py-16">
            <p className="text-gray-500 text-sm">
              {filter === 'all' ? 'No jobs yet. Start your first animation!' : `No ${filter} jobs.`}
            </p>
            {filter === 'all' && (
              <button
                onClick={() => setShowNew(true)}
                className="mt-4 flex items-center gap-2 mx-auto px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-sm rounded-lg transition-colors"
              >
                <Plus size={14} /> New Animation
              </button>
            )}
          </div>
        )}
        {filtered.map(job => (
          <JobCard
            key={job.job_id}
            job={job}
            onSelect={onSelect}
            onCancel={onCancel}
            onDelete={onDelete}
          />
        ))}
      </div>

      {showNew && (
        <NewAnimationDialog
          onClose={() => setShowNew(false)}
          onCreate={onCreate}
        />
      )}
    </div>
  )
}
