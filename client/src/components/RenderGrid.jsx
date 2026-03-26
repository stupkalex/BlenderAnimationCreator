import { useState } from 'react'
import { ZoomIn, X } from 'lucide-react'

const VIEW_LABELS = { side: 'Side', front: 'Front', top: 'Top', detail: 'Detail' }

export default function RenderGrid({ renders }) {
  const [lightbox, setLightbox] = useState(null)

  if (!renders?.length) {
    return (
      <div className="text-sm text-gray-500 text-center py-8">
        No renders yet
      </div>
    )
  }

  // Group by phase + iter
  const groups = {}
  for (const r of renders) {
    const key = `${r.phase}_iter${r.iter}`
    if (!groups[key]) groups[key] = { phase: r.phase, iter: r.iter, urls: r.urls ?? [] }
  }

  return (
    <div className="space-y-6">
      {Object.values(groups).map(g => (
        <div key={`${g.phase}_${g.iter}`}>
          <div className="text-xs font-medium text-gray-400 mb-2 capitalize">
            {g.phase} — iteration {g.iter}
          </div>
          <div className="grid grid-cols-2 gap-2">
            {g.urls.map(url => {
              const view = url.split('/').pop().replace('.jpg', '')
              return (
                <div
                  key={url}
                  className="relative group cursor-pointer rounded-lg overflow-hidden bg-gray-900 border border-gray-700"
                  onClick={() => setLightbox(url)}
                >
                  <img
                    src={url}
                    alt={view}
                    className="w-full object-cover"
                    loading="lazy"
                  />
                  <div className="absolute inset-0 bg-black/0 group-hover:bg-black/30 transition-colors flex items-center justify-center">
                    <ZoomIn size={20} className="text-white opacity-0 group-hover:opacity-100 transition-opacity" />
                  </div>
                  <div className="absolute bottom-1 left-1 text-[10px] bg-black/60 px-1.5 py-0.5 rounded text-gray-300">
                    {VIEW_LABELS[view] ?? view}
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      ))}

      {lightbox && (
        <div
          className="fixed inset-0 bg-black/90 flex items-center justify-center z-50 p-4"
          onClick={() => setLightbox(null)}
        >
          <button
            className="absolute top-4 right-4 p-2 rounded-full bg-gray-800 text-gray-300 hover:text-white"
            onClick={() => setLightbox(null)}
          >
            <X size={18} />
          </button>
          <img
            src={lightbox}
            alt="render"
            className="max-h-full max-w-full rounded-lg shadow-2xl"
            onClick={e => e.stopPropagation()}
          />
        </div>
      )}
    </div>
  )
}
