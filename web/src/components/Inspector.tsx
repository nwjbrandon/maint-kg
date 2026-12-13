import { useEffect, useState } from 'react'
import { getNode, type GraphNode, type NodeDetail } from '../api'
import { colorFor } from '../colors'
import DocumentViewer, { type DocTarget } from './DocumentViewer'

interface Props {
  collapsed: boolean
  onToggle: () => void
  selectedId: string | null
  /** The node as it appears in the current graph, shown while details load. */
  nodeHint: GraphNode | null
  onSelect: (id: string) => void
  onExpand: (id: string) => Promise<void>
  docTarget: DocTarget | null
  onOpenDoc: (docId: string, chunkId?: string | null) => void
  onCloseDoc: () => void
}

const ISO_RE = /^\d{4}-\d{2}-\d{2}(T[\d:.]+(Z|[+-]\d{2}:?\d{2})?)?$/

function formatValue(v: unknown): string {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'string') {
    if (ISO_RE.test(v) && v.includes('T')) {
      const d = new Date(v)
      if (!Number.isNaN(d.getTime())) return d.toISOString().replace('T', ' ').slice(0, 16) + ' UTC'
    }
    return v
  }
  if (typeof v === 'number' || typeof v === 'boolean') return String(v)
  if (Array.isArray(v) && v.every((x) => typeof x !== 'object')) return v.join(', ')
  return JSON.stringify(v)
}

export default function Inspector({
  collapsed,
  onToggle,
  selectedId,
  nodeHint,
  onSelect,
  onExpand,
  docTarget,
  onOpenDoc,
  onCloseDoc,
}: Props) {
  const [detail, setDetail] = useState<NodeDetail | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [expanding, setExpanding] = useState(false)

  useEffect(() => {
    setDetail(null)
    setError(null)
    if (!selectedId) return
    const ctrl = new AbortController()
    setLoading(true)
    getNode(selectedId, ctrl.signal)
      .then(setDetail)
      .catch((e: unknown) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : String(e))
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false)
      })
    return () => ctrl.abort()
  }, [selectedId])

  if (collapsed) {
    return (
      <div className="flex h-full flex-col items-center border-l border-slate-200 bg-white py-2">
        <button
          type="button"
          onClick={onToggle}
          title="Show inspector"
          className="rounded px-1.5 py-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
        >
          «
        </button>
        <span className="mt-3 text-[10px] font-semibold uppercase tracking-widest text-slate-400 [writing-mode:vertical-rl]">
          Inspector
        </span>
      </div>
    )
  }

  const node = detail?.node ?? nodeHint
  const props = node ? Object.entries(node.props ?? {}).sort(([a], [b]) => a.localeCompare(b)) : []

  // group neighbours by relationship type for a compact summary
  const neighborRows: { type: string; dir: 'out' | 'in'; other: GraphNode }[] = []
  if (detail && node) {
    const byId = new Map(detail.neighbors.nodes.map((n) => [n.id, n]))
    for (const e of detail.neighbors.edges) {
      const out = e.source === node.id
      const otherId = out ? e.target : e.source
      const other = byId.get(otherId)
      if (other) neighborRows.push({ type: e.type, dir: out ? 'out' : 'in', other })
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col border-l border-slate-200 bg-white">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-1.5">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">Inspector</span>
        <button
          type="button"
          onClick={onToggle}
          title="Collapse inspector"
          className="rounded px-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
        >
          »
        </button>
      </div>

      {docTarget ? (
        <div className="min-h-0 flex-1">
          <DocumentViewer target={docTarget} onClose={onCloseDoc} />
        </div>
      ) : !node ? (
        <div className="flex flex-1 items-center justify-center p-6 text-center text-slate-400">
          {loading ? 'Loading…' : error ? <span className="text-red-600">{error}</span> : 'Select a node in the graph to inspect it.'}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto">
          {/* header */}
          <div className="border-b border-slate-100 px-3 py-2">
            <div className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: colorFor(node.label) }} />
              <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">{node.label}</span>
              {node.labels?.filter((l) => l !== node.label).map((l) => (
                <span key={l} className="rounded bg-slate-100 px-1 text-[10px] text-slate-500">
                  {l}
                </span>
              ))}
            </div>
            <div className="mt-0.5 break-words text-[14px] font-semibold text-slate-900">{node.name || node.id}</div>
            <div className="break-all font-mono text-[10px] text-slate-400">{node.id}</div>
            <button
              type="button"
              disabled={expanding}
              onClick={async () => {
                setExpanding(true)
                try {
                  await onExpand(node.id)
                } catch (e) {
                  setError(e instanceof Error ? e.message : String(e))
                } finally {
                  setExpanding(false)
                }
              }}
              className="mt-1.5 rounded border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-50 disabled:opacity-50"
            >
              {expanding ? 'Expanding…' : 'Expand neighbours'}
            </button>
          </div>

          {error && <div className="mx-3 mt-2 rounded border border-red-200 bg-red-50 p-2 text-[11px] text-red-700">{error}</div>}

          {/* properties */}
          <Section title="Properties">
            {props.length === 0 ? (
              <div className="text-slate-400">No properties.</div>
            ) : (
              <table className="w-full table-fixed text-[11px]">
                <tbody>
                  {props.map(([k, v]) => (
                    <tr key={k} className="align-top">
                      <td className="w-[38%] truncate py-0.5 pr-2 text-slate-500" title={k}>
                        {k}
                      </td>
                      <td className="break-words py-0.5 text-slate-800">{formatValue(v)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Section>

          {/* documents */}
          <Section title={`Documents${detail ? ` (${detail.documents.length})` : ''}`}>
            {loading && !detail ? (
              <div className="text-slate-400">Loading…</div>
            ) : !detail || detail.documents.length === 0 ? (
              <div className="text-slate-400">No linked documents.</div>
            ) : (
              <ul className="space-y-0.5">
                {detail.documents.map((d) => (
                  <li key={d.doc_id}>
                    <button
                      type="button"
                      onClick={() => onOpenDoc(d.doc_id)}
                      className="group flex w-full items-baseline gap-2 rounded px-1 py-0.5 text-left hover:bg-slate-50"
                    >
                      <span className="shrink-0 font-mono text-[10px] text-sky-700 group-hover:underline">{d.doc_id}</span>
                      <span className="min-w-0 flex-1 truncate text-[11px] text-slate-700" title={d.title}>
                        {d.title}
                      </span>
                      {d.type && <span className="shrink-0 text-[10px] text-slate-400">{d.type}</span>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Section>

          {/* neighbours */}
          {detail && (
            <Section title={`Neighbours (${neighborRows.length})`}>
              {neighborRows.length === 0 ? (
                <div className="text-slate-400">None.</div>
              ) : (
                <ul className="space-y-0.5">
                  {neighborRows.slice(0, 60).map((r, i) => (
                    <li key={`${r.other.id}-${r.type}-${i}`}>
                      <button
                        type="button"
                        onClick={() => onSelect(r.other.id)}
                        className="flex w-full items-center gap-1.5 rounded px-1 py-0.5 text-left text-[11px] hover:bg-slate-50"
                      >
                        <span className="w-[42%] shrink-0 truncate font-mono text-[10px] text-slate-500">
                          {r.dir === 'out' ? `${r.type} →` : `← ${r.type}`}
                        </span>
                        <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: colorFor(r.other.label) }} />
                        <span className="truncate text-slate-700">{r.other.name || r.other.id}</span>
                      </button>
                    </li>
                  ))}
                  {neighborRows.length > 60 && <li className="px-1 text-[10px] text-slate-400">+{neighborRows.length - 60} more</li>}
                </ul>
              )}
            </Section>
          )}
        </div>
      )}
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="border-b border-slate-100 px-3 py-2">
      <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">{title}</div>
      {children}
    </div>
  )
}
