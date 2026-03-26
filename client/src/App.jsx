import { useState, useCallback } from 'react'
import { LayoutDashboard, Settings as SettingsIcon, History } from 'lucide-react'
import { useJobData } from './hooks/useJobData'
import Dashboard from './pages/Dashboard'
import JobDetail from './pages/JobDetail'
import Settings from './pages/Settings'

const NAV = [
  { key: 'dashboard', label: 'Dashboard',  Icon: LayoutDashboard },
  { key: 'settings',  label: 'Settings',   Icon: SettingsIcon },
]

export default function App() {
  const [page, setPage] = useState('dashboard')
  const [selectedJobId, setSelectedJobId] = useState(null)

  const { jobs, loading, fetchJobs, createJob, cancelJob, deleteJob, fetchJobDetail } = useJobData()

  const handleSelectJob = useCallback((id) => {
    setSelectedJobId(id)
    setPage('job-detail')
  }, [])

  const handleBack = useCallback(() => {
    setSelectedJobId(null)
    setPage('dashboard')
  }, [])

  const handleCreate = useCallback(async (body) => {
    await createJob(body)
    await fetchJobs()
  }, [createJob, fetchJobs])

  const handleCancel = useCallback(async (id) => {
    await cancelJob(id)
    await fetchJobs()
  }, [cancelJob, fetchJobs])

  const handleDelete = useCallback(async (id) => {
    await deleteJob(id)
    await fetchJobs()
    if (selectedJobId === id) handleBack()
  }, [deleteJob, fetchJobs, selectedJobId, handleBack])

  const activeJobs = jobs.filter(j => j.state === 'running').length

  return (
    <div className="flex h-screen bg-gray-950 text-gray-200">
      {/* Sidebar */}
      <aside className="w-52 shrink-0 bg-gray-900 border-r border-gray-800 flex flex-col">
        {/* Logo */}
        <div className="px-4 py-4 border-b border-gray-800">
          <div className="flex items-center gap-2.5">
            <div className="w-7 h-7 rounded-lg bg-blue-600 flex items-center justify-center text-xs font-bold text-white">
              A
            </div>
            <div>
              <div className="text-sm font-semibold text-gray-100 leading-tight">Animation</div>
              <div className="text-xs text-gray-500 leading-tight">Pipeline</div>
            </div>
          </div>
        </div>

        {/* Nav */}
        <nav className="flex-1 px-3 py-3 space-y-1">
          {NAV.map(({ key, label, Icon }) => (
            <button
              key={key}
              onClick={() => { setPage(key); setSelectedJobId(null) }}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                (page === key || (page === 'job-detail' && key === 'dashboard'))
                  ? 'bg-gray-800 text-gray-100'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-gray-800/50'
              }`}
            >
              <Icon size={15} />
              {label}
              {key === 'dashboard' && activeJobs > 0 && (
                <span className="ml-auto text-xs bg-blue-500/20 text-blue-400 px-1.5 py-0.5 rounded-full font-medium">
                  {activeJobs}
                </span>
              )}
            </button>
          ))}
        </nav>

        {/* Footer */}
        <div className="px-4 py-3 border-t border-gray-800">
          <p className="text-xs text-gray-600">Phase 5.1 MVP</p>
        </div>
      </aside>

      {/* Main content */}
      <main className="flex-1 min-w-0 flex flex-col">
        {page === 'dashboard' && (
          <Dashboard
            jobs={jobs}
            loading={loading}
            onSelect={handleSelectJob}
            onCreate={handleCreate}
            onCancel={handleCancel}
            onDelete={handleDelete}
            onRefresh={fetchJobs}
          />
        )}
        {page === 'job-detail' && selectedJobId && (
          <JobDetail
            jobId={selectedJobId}
            jobs={jobs}
            onBack={handleBack}
            onCancel={handleCancel}
            fetchJobDetail={fetchJobDetail}
          />
        )}
        {page === 'settings' && <Settings />}
      </main>
    </div>
  )
}
