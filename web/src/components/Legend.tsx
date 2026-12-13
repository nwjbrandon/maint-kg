import { colorFor } from '../colors'

interface Props {
  /** label -> count of nodes currently in the graph */
  counts: Record<string, number>
  hiddenTypes: Set<string>
  unlabelledTypes: Set<string>
  onToggleType: (label: string) => void
  onToggleLabel: (label: string) => void
}

/** Colour legend; click a row to hide/show that node type, "Aa" toggles its text labels. */
export default function Legend({ counts, hiddenTypes, unlabelledTypes, onToggleType, onToggleLabel }: Props) {
  const labels = Object.keys(counts).sort()
  if (labels.length === 0) return null
  return (
    <div className="pointer-events-auto max-h-full overflow-y-auto rounded-md border border-slate-200 bg-white/95 p-2 shadow-sm backdrop-blur">
      <div className="mb-1 flex items-center justify-between gap-3 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
        <span>Legend</span>
        <span title="Toggle text labels per type">Aa</span>
      </div>
      <ul className="space-y-0.5">
        {labels.map((l) => {
          const hidden = hiddenTypes.has(l)
          const noLabel = unlabelledTypes.has(l)
          return (
            <li key={l} className="flex items-center justify-between gap-3">
              <button
                type="button"
                onClick={() => onToggleType(l)}
                title={hidden ? `Show ${l} nodes` : `Hide ${l} nodes`}
                className={`flex min-w-0 items-center gap-1.5 text-left text-[11px] ${hidden ? 'text-slate-300 line-through' : 'text-slate-600 hover:text-slate-900'}`}
              >
                <span
                  className="inline-block h-2.5 w-2.5 shrink-0 rounded-full"
                  style={{ backgroundColor: hidden ? '#e2e8f0' : colorFor(l) }}
                />
                <span className="truncate">{l}</span>
                <span className="text-slate-400">{counts[l]}</span>
              </button>
              <input
                type="checkbox"
                className="h-3 w-3 accent-slate-600"
                checked={!noLabel}
                onChange={() => onToggleLabel(l)}
                title={`Show ${l} text labels`}
              />
            </li>
          )
        })}
      </ul>
    </div>
  )
}
