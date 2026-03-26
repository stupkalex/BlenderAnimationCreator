import { useState, useCallback } from 'react'
import { useWebSocket } from './useWebSocket'

const API = '/api'

async function apiFetch(path, opts = {}) {
  const res = await fetch(API + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error(err.detail || res.statusText)
  }
  return res.json()
}

export function useJobData() {
  const [jobs, setJobs] = useState([])
  const [loading, setLoading] = useState(true)

  const upsertJob = useCallback((updated) => {
    setJobs(prev => {
      const idx = prev.findIndex(j => j.job_id === updated.job_id)
      if (idx === -1) return [updated, ...prev]
      const next = [...prev]
      next[idx] = { ...prev[idx], ...updated }
      return next
    })
  }, [])

  const handleWsMessage = useCallback((msg) => {
    if (msg.type === 'init') {
      setJobs(msg.jobs || [])
      setLoading(false)
      return
    }
    if (!msg.job_id) return

    if (msg.type === 'job_created') {
      // Refresh full job from API
      apiFetch(`/jobs/${msg.job_id}`).then(upsertJob).catch(() => {})
      return
    }

    // For all other events, patch the relevant job fields
    setJobs(prev => {
      const idx = prev.findIndex(j => j.job_id === msg.job_id)
      if (idx === -1) return prev
      const job = prev[idx]
      let patch = {}

      if (msg.type === 'status_change') {
        patch = {
          pipeline_status: msg.data.to,
          current_phase: msg.data.phase ?? job.current_phase,
          iteration: msg.data.iteration ?? job.iteration,
          tokens_used: msg.data.tokens_used ?? job.tokens_used,
          state: 'running',
        }
      } else if (msg.type === 'heartbeat') {
        patch = {
          tokens_used: msg.data.tokens_used ?? job.tokens_used,
          cost_usd: msg.data.cost ?? job.cost_usd,
        }
      } else if (msg.type === 'done') {
        patch = { state: 'done', export_urls: msg.data.export_urls, finished_at: msg.ts }
      } else if (msg.type === 'escalated') {
        patch = { state: 'escalated', error: msg.data.detail, finished_at: msg.ts }
      } else if (msg.type === 'queued') {
        patch = { state: 'queued' }
      }

      if (!Object.keys(patch).length) return prev
      const next = [...prev]
      next[idx] = { ...job, ...patch }
      return next
    })
  }, [upsertJob])

  useWebSocket(handleWsMessage)

  const fetchJobs = useCallback(async () => {
    try {
      const data = await apiFetch('/jobs')
      setJobs(data)
    } finally {
      setLoading(false)
    }
  }, [])

  const createJob = useCallback((body) => apiFetch('/jobs', {
    method: 'POST',
    body: JSON.stringify(body),
  }), [])

  const cancelJob = useCallback((id) => apiFetch(`/jobs/${id}/cancel`, { method: 'POST' }), [])
  const deleteJob = useCallback((id) => apiFetch(`/jobs/${id}`, { method: 'DELETE' }), [])

  const fetchJobDetail = useCallback((id) => apiFetch(`/jobs/${id}`), [])

  return { jobs, loading, fetchJobs, createJob, cancelJob, deleteJob, fetchJobDetail }
}
