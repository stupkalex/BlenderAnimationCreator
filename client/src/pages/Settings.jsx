import { useState, useEffect } from 'react'
import { Save, Eye, EyeOff, Search, CheckCircle, XCircle, Loader } from 'lucide-react'

async function apiFetch(path, opts = {}) {
  const res = await fetch('/api' + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error(err.detail || res.statusText)
  }
  return res.json()
}

function Field({ label, hint, children }) {
  return (
    <div>
      <label className="block text-xs font-medium text-gray-400 mb-1.5">{label}</label>
      {children}
      {hint && <p className="mt-1 text-xs text-gray-600">{hint}</p>}
    </div>
  )
}

export default function Settings() {
  const [form, setForm] = useState({
    api_key: '',
    blend_file: '',
    blender_executable: '',
    max_parallel: 2,
    budget_tokens: 500000,
    budget_time: 1800,
  })
  const [showKey, setShowKey] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState('')
  const [keyTest, setKeyTest] = useState(null)   // null | 'testing' | {ok, message}
  const [blenderDetect, setBlenderDetect] = useState(null)

  useEffect(() => {
    apiFetch('/settings').then(data => {
      setForm(f => ({ ...f, ...data }))
      setLoading(false)
    })
  }, [])

  function set(key, val) {
    setForm(f => ({ ...f, [key]: val }))
    setSaved(false)
  }

  async function handleSave(e) {
    e.preventDefault()
    setSaving(true)
    setError('')
    try {
      await apiFetch('/settings', {
        method: 'PUT',
        body: JSON.stringify(form),
      })
      setSaved(true)
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  async function handleTestKey() {
    setKeyTest('testing')
    try {
      const res = await apiFetch('/settings/test-api-key', {
        method: 'POST',
        body: JSON.stringify({ api_key: form.api_key }),
      })
      setKeyTest(res)
    } catch (err) {
      setKeyTest({ ok: false, message: err.message })
    }
  }

  async function handleDetectBlender() {
    setBlenderDetect('searching')
    try {
      const res = await apiFetch('/settings/detect-blender')
      setBlenderDetect(res)
      if (res.found && res.path) {
        set('blender_executable', res.path)
      }
    } catch (err) {
      setBlenderDetect({ found: false, path: '', version: '' })
    }
  }

  if (loading) return (
    <div className="flex items-center justify-center h-full text-gray-500 text-sm">Loading…</div>
  )

  return (
    <div className="flex flex-col h-full">
      <div className="px-6 py-4 border-b border-gray-800">
        <h1 className="text-base font-semibold text-gray-100">Settings</h1>
        <p className="text-xs text-gray-500 mt-0.5">Server-side configuration. API keys never leave the server.</p>
      </div>

      <div className="flex-1 overflow-y-auto px-6 py-6">
        <form onSubmit={handleSave} className="max-w-xl space-y-6">

          {/* API Key section */}
          <div className="space-y-3">
            <h2 className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Anthropic API</h2>

            <Field label="API Key" hint="Stored on server only. Client sees a masked version.">
              <div className="flex gap-2">
                <div className="relative flex-1">
                  <input
                    type={showKey ? 'text' : 'password'}
                    value={form.api_key}
                    onChange={e => set('api_key', e.target.value)}
                    placeholder="sk-ant-…"
                    className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500 pr-9"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey(v => !v)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-gray-500 hover:text-gray-300"
                  >
                    {showKey ? <EyeOff size={14} /> : <Eye size={14} />}
                  </button>
                </div>
                <button
                  type="button"
                  onClick={handleTestKey}
                  disabled={keyTest === 'testing'}
                  className="px-3 py-2 rounded-lg border border-gray-700 text-sm text-gray-300 hover:bg-gray-700 transition-colors disabled:opacity-50 shrink-0"
                >
                  {keyTest === 'testing' ? <Loader size={14} className="animate-spin" /> : 'Test'}
                </button>
              </div>
              {keyTest && keyTest !== 'testing' && (
                <div className={`mt-2 flex items-center gap-2 text-xs ${keyTest.ok ? 'text-green-400' : 'text-red-400'}`}>
                  {keyTest.ok ? <CheckCircle size={12} /> : <XCircle size={12} />}
                  {keyTest.message}
                </div>
              )}
            </Field>
          </div>

          {/* Blender section */}
          <div className="space-y-3">
            <h2 className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Blender</h2>

            <Field label=".blend File Path" hint="Absolute path to ecorche.blend on the server.">
              <input
                type="text"
                value={form.blend_file}
                onChange={e => set('blend_file', e.target.value)}
                placeholder="/path/to/ecorche.blend"
                className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
              />
            </Field>

            <Field label="Blender Executable" hint="Leave empty to use 'blender' from PATH.">
              <div className="flex gap-2">
                <input
                  type="text"
                  value={form.blender_executable}
                  onChange={e => set('blender_executable', e.target.value)}
                  placeholder="blender  (or full path)"
                  className="flex-1 bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
                />
                <button
                  type="button"
                  onClick={handleDetectBlender}
                  disabled={blenderDetect === 'searching'}
                  className="flex items-center gap-1.5 px-3 py-2 rounded-lg border border-gray-700 text-sm text-gray-300 hover:bg-gray-700 transition-colors disabled:opacity-50 shrink-0"
                >
                  {blenderDetect === 'searching'
                    ? <Loader size={14} className="animate-spin" />
                    : <Search size={14} />}
                  Detect
                </button>
              </div>
              {blenderDetect && blenderDetect !== 'searching' && (
                <div className={`mt-2 flex items-center gap-2 text-xs ${blenderDetect.found ? 'text-green-400' : 'text-yellow-400'}`}>
                  {blenderDetect.found
                    ? <><CheckCircle size={12} /> {blenderDetect.version} — {blenderDetect.path}</>
                    : <><XCircle size={12} /> Blender not found in PATH or common locations</>}
                </div>
              )}
            </Field>
          </div>

          {/* Job defaults */}
          <div className="space-y-3">
            <h2 className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Job Defaults</h2>

            <div className="grid grid-cols-3 gap-3">
              <Field label="Max parallel jobs">
                <input
                  type="number"
                  value={form.max_parallel}
                  onChange={e => set('max_parallel', +e.target.value)}
                  min={1} max={8}
                  className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
                />
              </Field>
              <Field label="Token budget">
                <input
                  type="number"
                  value={form.budget_tokens}
                  onChange={e => set('budget_tokens', +e.target.value)}
                  step={50000} min={50000}
                  className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
                />
              </Field>
              <Field label="Time limit (sec)">
                <input
                  type="number"
                  value={form.budget_time}
                  onChange={e => set('budget_time', +e.target.value)}
                  step={300} min={300}
                  className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
                />
              </Field>
            </div>
          </div>

          {error && (
            <p className="text-sm text-red-400 bg-red-500/10 px-3 py-2 rounded-lg">{error}</p>
          )}

          <button
            type="submit"
            disabled={saving}
            className="flex items-center gap-2 px-5 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors"
          >
            {saving
              ? <Loader size={14} className="animate-spin" />
              : saved
              ? <CheckCircle size={14} />
              : <Save size={14} />}
            {saving ? 'Saving…' : saved ? 'Saved!' : 'Save Settings'}
          </button>
        </form>
      </div>
    </div>
  )
}
