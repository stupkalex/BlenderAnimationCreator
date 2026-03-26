import { Check, Loader, AlertCircle, Clock } from 'lucide-react'

const STAGES = [
  { key: 'INIT',          label: 'Init' },
  { key: 'SPEC_WRITING',  label: 'Spec Writing' },
  { key: 'POSING',        label: 'Posing' },
  { key: 'VERIFYING',     label: 'Verifying' },
  { key: 'RENDERING',     label: 'Rendering' },
  { key: 'REVIEWING',     label: 'Trainer Review' },
  { key: 'ANIMATING',     label: 'Animating' },
  { key: 'ANIM_VERIFYING',label: 'Anim Verify' },
  { key: 'FINAL_REVIEW',  label: 'Final Review' },
  { key: 'EXPORTING',     label: 'Exporting' },
  { key: 'DONE',          label: 'Done' },
]

function stageStatus(stageKey, currentStatus, jobState) {
  if (jobState === 'escalated' || jobState === 'cancelled') {
    const cur = STAGES.findIndex(s => s.key === currentStatus)
    const me  = STAGES.findIndex(s => s.key === stageKey)
    if (me < cur) return 'done'
    if (me === cur) return 'error'
    return 'pending'
  }
  const cur = STAGES.findIndex(s => s.key === currentStatus)
  const me  = STAGES.findIndex(s => s.key === stageKey)
  if (currentStatus === 'DONE') return 'done'
  if (me < cur) return 'done'
  if (me === cur) return 'active'
  return 'pending'
}

export default function PipelineStages({ job }) {
  const { pipeline_status, state, iteration, current_phase } = job

  return (
    <div className="space-y-1">
      {STAGES.map(({ key, label }) => {
        const status = stageStatus(key, pipeline_status, state)
        const isCurrent = key === pipeline_status

        return (
          <div
            key={key}
            className={`flex items-center gap-3 px-3 py-2 rounded-lg transition-colors ${
              isCurrent ? 'bg-blue-500/10 border border-blue-500/20' : ''
            }`}
          >
            {/* Icon */}
            <div className={`shrink-0 w-6 h-6 rounded-full flex items-center justify-center ${
              status === 'done'    ? 'bg-green-500/20 text-green-400' :
              status === 'active' ? 'bg-blue-500/20 text-blue-400' :
              status === 'error'  ? 'bg-red-500/20 text-red-400' :
              'bg-gray-700/50 text-gray-600'
            }`}>
              {status === 'done'   && <Check size={11} />}
              {status === 'active' && <Loader size={11} className="animate-spin" />}
              {status === 'error'  && <AlertCircle size={11} />}
              {status === 'pending'&& <Clock size={11} />}
            </div>

            {/* Label */}
            <span className={`text-sm flex-1 ${
              status === 'done'    ? 'text-gray-400' :
              status === 'active' ? 'text-blue-300 font-medium' :
              status === 'error'  ? 'text-red-400' :
              'text-gray-600'
            }`}>
              {label}
            </span>

            {/* Badge */}
            {isCurrent && current_phase && (
              <span className="text-xs text-blue-400 font-mono">{current_phase}</span>
            )}
            {isCurrent && iteration > 0 && (
              <span className="text-xs text-gray-500">iter {iteration}</span>
            )}
          </div>
        )
      })}
    </div>
  )
}
