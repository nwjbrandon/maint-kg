import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { getDocument, type DocumentDetail } from '../api'

export interface DocTarget {
  docId: string
  chunkId?: string | null
  /** Bumped on every open request so re-clicking the same citation re-scrolls. */
  nonce: number
}

interface Props {
  target: DocTarget
  onClose: () => void
}

export default function DocumentViewer({ target, onClose }: Props) {
  const [doc, setDoc] = useState<DocumentDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const ctrl = new AbortController()
    setLoading(true)
    setError(null)
    setDoc((d) => (d && d.id === target.docId ? d : null))
    getDocument(target.docId, ctrl.signal)
      .then((d) => setDoc(d))
      .catch((e: unknown) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : String(e))
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false)
      })
    return () => ctrl.abort()
  }, [target.docId])

  // Scroll to and highlight the target chunk once the document is rendered.
  useEffect(() => {
    if (!doc) return
    const container = scrollRef.current
    if (!target.chunkId) {
      container?.scrollTo({ top: 0 })
      return
    }
    const el = document.getElementById(`chunk-${target.chunkId}`)
    if (!el) return
    el.classList.remove('chunk-highlight')
    // force reflow so the highlight animation restarts
    void el.offsetWidth
    el.classList.add('chunk-highlight')
    el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [doc, target.chunkId, target.nonce])

  const chunks = doc ? [...doc.chunks].sort((a, b) => a.n - b.n) : []
  const missingTarget = doc && target.chunkId && !doc.chunks.some((c) => c.id === target.chunkId)

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-start gap-2 border-b border-slate-200 px-3 py-2">
        <div className="min-w-0 flex-1">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
            Document{doc?.type ? ` · ${doc.type}` : ''}
          </div>
          <div className="truncate text-[13px] font-semibold text-slate-800" title={doc?.title ?? target.docId}>
            {doc?.title ?? target.docId}
          </div>
          <div className="truncate font-mono text-[10px] text-slate-400" title={doc?.path ?? undefined}>
            {target.docId}
            {doc?.path ? ` · ${doc.path}` : ''}
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="shrink-0 rounded px-1.5 py-0.5 text-[11px] text-slate-500 hover:bg-slate-100 hover:text-slate-800"
        >
          ← Back
        </button>
      </div>
      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto px-3 py-2">
        {loading && !doc && <div className="py-6 text-center text-slate-400">Loading document…</div>}
        {error && <div className="rounded border border-red-200 bg-red-50 p-2 text-red-700">Could not load document: {error}</div>}
        {missingTarget && (
          <div className="mb-2 rounded border border-amber-200 bg-amber-50 px-2 py-1 text-[11px] text-amber-800">
            Cited chunk <span className="font-mono">{target.chunkId}</span> not found in this document.
          </div>
        )}
        {doc && chunks.length === 0 && <div className="py-6 text-center text-slate-400">This document has no text chunks.</div>}
        {chunks.map((c, i) => {
          const showSection = c.section && c.section !== chunks[i - 1]?.section
          return (
            <section
              key={c.id}
              id={`chunk-${c.id}`}
              className={`scroll-mt-2 rounded px-2 py-1.5 ${c.id === target.chunkId ? 'chunk-highlight' : ''}`}
            >
              {(showSection || c.page != null) && (
                <div className="mb-0.5 flex items-baseline justify-between gap-2 text-[10px] text-slate-400">
                  <span className="truncate font-semibold uppercase tracking-wide">{showSection ? c.section : ''}</span>
                  {c.page != null && <span className="shrink-0">p. {c.page}</span>}
                </div>
              )}
              <div className="prose prose-sm prose-slate max-w-none text-[12px] leading-relaxed prose-headings:text-[13px] prose-p:my-1 prose-li:my-0">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{c.text}</ReactMarkdown>
              </div>
            </section>
          )
        })}
      </div>
    </div>
  )
}
