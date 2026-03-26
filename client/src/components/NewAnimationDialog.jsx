import { useState } from 'react'
import { X, Play } from 'lucide-react'

const EXERCISES = [
  { value: 'push_up',     label: 'Push Up' },
  { value: 'squat',       label: 'Squat' },
  { value: 'bench_press', label: 'Bench Press' },
  { value: 'deadlift',    label: 'Deadlift' },
  { value: 'pull_up',     label: 'Pull Up' },
]

const VARIANTS = {
  push_up:     ['standard', 'diamond', 'wide'],
  squat:       ['standard', 'barbell', 'sumo'],
  bench_press: ['flat', 'incline', 'decline'],
  deadlift:    ['standard', 'sumo', 'romanian'],
  pull_up:     ['standard', 'wide', 'chin_up'],
}

export default function NewAnimationDialog({ onClose, onCreate }) {
  const [exercise, setExercise] = useState('push_up')
  const [variant, setVariant]   = useState('standard')
  const [useCached, setUseCached] = useState(true)
  const [budgetTokens, setBudgetTokens] = useState(500000)
  const [budgetTime, setBudgetTime] = useState(1800)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      await onCreate({
        exercise,
        variant,
        use_cached_spec: useCached,
        budget_tokens: budgetTokens,
        budget_time: budgetTime,
      })
      onClose()
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  function handleExerciseChange(v) {
    setExercise(v)
    setVariant(VARIANTS[v]?.[0] ?? 'standard')
  }

  return (
    <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4">
      <div className="bg-gray-800 border border-gray-700 rounded-2xl w-full max-w-md shadow-2xl fade-in">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-gray-700">
          <h2 className="text-base font-semibold text-gray-100">New Animation</h2>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-gray-400 hover:text-gray-200 hover:bg-gray-700 transition-colors"
          >
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {/* Exercise */}
          <div>
            <label className="block text-xs font-medium text-gray-400 mb-1.5">Exercise</label>
            <select
              value={exercise}
              onChange={e => handleExerciseChange(e.target.value)}
              className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
            >
              {EXERCISES.map(ex => (
                <option key={ex.value} value={ex.value}>{ex.label}</option>
              ))}
            </select>
          </div>

          {/* Variant */}
          <div>
            <label className="block text-xs font-medium text-gray-400 mb-1.5">Variant</label>
            <select
              value={variant}
              onChange={e => setVariant(e.target.value)}
              className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
            >
              {(VARIANTS[exercise] ?? ['standard']).map(v => (
                <option key={v} value={v} className="capitalize">{v.replace(/_/g, ' ')}</option>
              ))}
            </select>
          </div>

          {/* Use cached spec */}
          <label className="flex items-center gap-3 cursor-pointer">
            <input
              type="checkbox"
              checked={useCached}
              onChange={e => setUseCached(e.target.checked)}
              className="w-4 h-4 rounded accent-blue-500"
            />
            <span className="text-sm text-gray-300">Use cached spec (skip spec writing)</span>
          </label>

          {/* Budgets */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-gray-400 mb-1.5">
                Token budget
              </label>
              <input
                type="number"
                value={budgetTokens}
                onChange={e => setBudgetTokens(+e.target.value)}
                step={50000}
                min={50000}
                className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-400 mb-1.5">
                Time limit (sec)
              </label>
              <input
                type="number"
                value={budgetTime}
                onChange={e => setBudgetTime(+e.target.value)}
                step={300}
                min={300}
                className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          {error && (
            <p className="text-sm text-red-400 bg-red-500/10 px-3 py-2 rounded-lg">{error}</p>
          )}

          {/* Actions */}
          <div className="flex gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 px-4 py-2 rounded-lg border border-gray-700 text-sm text-gray-300 hover:bg-gray-700 transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={loading}
              className="flex-1 flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed text-sm font-medium text-white transition-colors"
            >
              <Play size={14} />
              {loading ? 'Starting…' : 'Start'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
