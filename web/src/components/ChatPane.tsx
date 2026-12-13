import { useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { streamChat, type ChatMessage, type Citation, type GraphData, type ToolCall } from '../api'

export const EXAMPLE_QUESTIONS = [
  'What maintenance happened on AHU-03 in the 14 days before its last incident?',
  'Which SOP applies to a supply-air temperature fault, and was it followed?',
  "Which vendor's PMs most often precede incidents?",
  'Show the history of AHU-01 over the last 3 months',
  'Which incidents had an inferred root cause?',
  'What feeds Zone L2-E?',
]

interface UiMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  tools: ToolCall[]
  citations: Citation[]
  error?: string
  streaming: boolean
}

interface Props {
  onGraph: (g: GraphData) => void
  onOpenDoc: (docId: string, chunkId?: string | null) => void
}

const uid = () =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

function getSessionId(): string {
  try {
    const existing = sessionStorage.getItem('maintkg.session')
    if (existing) return existing
    const id = uid()
    sessionStorage.setItem('maintkg.session', id)
    return id
  } catch {
    return uid()
  }
}

const DOC_ID_RE = /^[A-Z]+-[A-Z0-9-]+$/
const CITE_PREFIX = '#cite:'

/**
 * Rewrite bracketed doc ids such as `[INC-0042]` or `[INC-0042, SOP-AHU-01]` into markdown
 * links with a `#cite:` href, which the custom <a> renderer turns into chips.
 * Code spans/blocks and existing markdown links are left alone.
 */
export function linkifyCitations(text: string, citationIds: Set<string>): string {
  const isDocId = (s: string) => citationIds.has(s) || DOC_ID_RE.test(s)
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
    .map((seg, i) => {
      if (i % 2 === 1) return seg // code
      return seg.replace(/\[([^[\]\n]{2,200})\](?!\(|:)/g, (whole, inner: string) => {
        const parts = inner
          .split(/\s*[,;]\s*/)
          .map((p) => p.trim())
          .filter(Boolean)
        if (parts.length === 0 || !parts.every(isDocId)) return whole
        return parts.map((p) => `[${p}](${CITE_PREFIX}${encodeURIComponent(p)})`).join(' ')
      })
    })
    .join('')
}

export default function ChatPane({ onGraph, onOpenDoc }: Props) {
  const [messages, setMessages] = useState<UiMessage[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const sessionRef = useRef<string>(getSessionId())
  const abortRef = useRef<AbortController | null>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const stickToBottom = useRef(true)

  // Auto-scroll while streaming unless the user scrolled up.
  useEffect(() => {
    const el = listRef.current
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight
  }, [messages])

  useEffect(() => () => abortRef.current?.abort(), [])

  const patch = (id: string, fn: (m: UiMessage) => UiMessage) =>
    setMessages((ms) => ms.map((m) => (m.id === id ? fn(m) : m)))

  async function send(text: string) {
    const q = text.trim()
    if (!q || busy) return
    const history: ChatMessage[] = messages
      .filter((m) => m.content.trim() && !m.streaming)
      .map((m) => ({ role: m.role, content: m.content }))
    history.push({ role: 'user', content: q })

    const userMsg: UiMessage = { id: uid(), role: 'user', content: q, tools: [], citations: [], streaming: false }
    const botId = uid()
    const botMsg: UiMessage = { id: botId, role: 'assistant', content: '', tools: [], citations: [], streaming: true }
    setMessages((ms) => [...ms, userMsg, botMsg])
    setInput('')
    setBusy(true)
    stickToBottom.current = true

    const ctrl = new AbortController()
    abortRef.current = ctrl
    try {
      await streamChat(
        history,
        sessionRef.current,
        (ev) => {
          switch (ev.type) {
            case 'token':
              patch(botId, (m) => ({ ...m, content: m.content + ev.data.text }))
              break
            case 'tool':
              patch(botId, (m) => ({ ...m, tools: [...m.tools, ev.data] }))
              break
            case 'graph':
              onGraph(ev.data)
              break
            case 'citations':
              patch(botId, (m) => ({ ...m, citations: ev.data }))
              break
            case 'error':
              patch(botId, (m) => ({ ...m, error: ev.data.message }))
              break
            case 'done':
              patch(botId, (m) => ({ ...m, streaming: false }))
              break
          }
        },
        ctrl.signal,
      )
    } catch (e) {
      if (!ctrl.signal.aborted) {
        patch(botId, (m) => ({ ...m, error: e instanceof Error ? e.message : String(e) }))
      }
    } finally {
      patch(botId, (m) => ({
        ...m,
        streaming: false,
        error: m.error ?? (ctrl.signal.aborted ? 'Stopped.' : undefined),
      }))
      setBusy(false)
      abortRef.current = null
      inputRef.current?.focus()
    }
  }

  function reset() {
    abortRef.current?.abort()
    setMessages([])
    const id = uid()
    sessionRef.current = id
    try {
      sessionStorage.setItem('maintkg.session', id)
    } catch {
      /* ignore */
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-white">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-1.5">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">Chat</span>
        {messages.length > 0 && (
          <button type="button" onClick={reset} className="text-[11px] text-slate-400 hover:text-slate-700">
            New conversation
          </button>
        )}
      </div>

      <div
        ref={listRef}
        onScroll={(e) => {
          const el = e.currentTarget
          stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
        }}
        className="min-h-0 flex-1 overflow-y-auto px-3 py-3"
      >
        {messages.length === 0 ? (
          <EmptyState onPick={(q) => void send(q)} />
        ) : (
          <div className="space-y-4">
            {messages.map((m) =>
              m.role === 'user' ? (
                <div key={m.id} className="flex justify-end">
                  <div className="max-w-[85%] whitespace-pre-wrap rounded-lg rounded-br-sm bg-slate-800 px-3 py-2 text-[13px] text-white">
                    {m.content}
                  </div>
                </div>
              ) : (
                <AssistantMessage key={m.id} msg={m} onOpenDoc={onOpenDoc} />
              ),
            )}
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault()
          void send(input)
        }}
        className="border-t border-slate-200 p-2"
      >
        <div className="flex items-end gap-2 rounded-lg border border-slate-300 bg-white px-2 py-1.5 focus-within:border-slate-500 focus-within:ring-1 focus-within:ring-slate-300">
          <textarea
            ref={inputRef}
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void send(input)
              }
            }}
            placeholder="Ask about assets, incidents, work orders, SOPs…"
            className="max-h-32 min-h-[1.5rem] flex-1 resize-none bg-transparent text-[13px] leading-6 outline-none placeholder:text-slate-400"
            style={{ fieldSizing: 'content' } as React.CSSProperties}
          />
          {busy ? (
            <button
              type="button"
              onClick={() => abortRef.current?.abort()}
              className="rounded-md border border-slate-300 px-2.5 py-1 text-[12px] font-medium text-slate-700 hover:bg-slate-50"
            >
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim()}
              className="rounded-md bg-slate-800 px-2.5 py-1 text-[12px] font-medium text-white hover:bg-slate-700 disabled:opacity-40"
            >
              Send
            </button>
          )}
        </div>
        <div className="mt-1 px-1 text-[10px] text-slate-400">Enter to send · Shift+Enter for a new line</div>
      </form>
    </div>
  )
}

function EmptyState({ onPick }: { onPick: (q: string) => void }) {
  return (
    <div className="flex h-full flex-col justify-center">
      <div className="mb-1 text-[15px] font-semibold text-slate-800">Ask the facilities knowledge graph</div>
      <p className="mb-4 text-[12px] text-slate-500">
        Answers are grounded in the maintenance graph and cite their source documents. Try one of these:
      </p>
      <div className="flex flex-col gap-1.5">
        {EXAMPLE_QUESTIONS.map((q) => (
          <button
            key={q}
            type="button"
            onClick={() => onPick(q)}
            className="rounded-md border border-slate-200 bg-slate-50 px-3 py-1.5 text-left text-[12px] text-slate-700 hover:border-slate-300 hover:bg-white"
          >
            {q}
          </button>
        ))}
      </div>
    </div>
  )
}

function AssistantMessage({ msg, onOpenDoc }: { msg: UiMessage; onOpenDoc: Props['onOpenDoc'] }) {
  const citationIds = useMemo(() => new Set(msg.citations.map((c) => c.doc_id)), [msg.citations])
  const byDoc = useMemo(() => {
    const m = new Map<string, Citation>()
    for (const c of msg.citations) {
      const prev = m.get(c.doc_id)
      if (!prev || (!prev.chunk_id && c.chunk_id)) m.set(c.doc_id, c)
    }
    return m
  }, [msg.citations])

  const markdown = useMemo(() => linkifyCitations(msg.content, citationIds), [msg.content, citationIds])

  const components = useMemo<Components>(
    () => ({
      a: ({ href, children, ...rest }) => {
        if (href?.startsWith(CITE_PREFIX)) {
          const docId = decodeURIComponent(href.slice(CITE_PREFIX.length))
          const c = byDoc.get(docId)
          return (
            <CiteChip docId={docId} citation={c} onClick={() => onOpenDoc(docId, c?.chunk_id)} />
          )
        }
        return (
          <a href={href} target="_blank" rel="noreferrer" {...rest}>
            {children}
          </a>
        )
      },
    }),
    [byDoc, onOpenDoc],
  )

  const lastTool = msg.tools[msg.tools.length - 1]
  const uniqueCitations = [...byDoc.values()]

  return (
    <div className="text-[13px]">
      {msg.streaming && (lastTool || !msg.content) && (
        <div className="mb-1.5 flex items-center gap-1.5 text-[11px] text-slate-500">
          <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-500" />
          {lastTool ? (
            <span>
              Searching graph…: <span className="font-mono text-slate-700">{lastTool.name}</span>
            </span>
          ) : (
            <span>Thinking…</span>
          )}
        </div>
      )}

      {msg.content && (
        <div className="prose prose-sm prose-slate max-w-none text-[13px] leading-relaxed prose-headings:mb-1 prose-headings:mt-3 prose-headings:text-[14px] prose-p:my-1.5 prose-ul:my-1.5 prose-ol:my-1.5 prose-li:my-0.5 prose-pre:text-[11px] prose-table:text-[12px] prose-th:py-1 prose-td:py-1">
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
            {markdown}
          </ReactMarkdown>
          {msg.streaming && <span className="ml-0.5 inline-block h-3.5 w-1.5 animate-pulse bg-slate-400 align-middle" />}
        </div>
      )}

      {msg.error && (
        <div className="mt-1.5 rounded border border-red-200 bg-red-50 px-2 py-1 text-[12px] text-red-700">{msg.error}</div>
      )}

      {uniqueCitations.length > 0 && (
        <div className="mt-2">
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">Sources</div>
          <ul className="space-y-0.5">
            {uniqueCitations.map((c) => (
              <li key={c.doc_id}>
                <button
                  type="button"
                  onClick={() => onOpenDoc(c.doc_id, c.chunk_id)}
                  className="group flex w-full items-baseline gap-2 rounded px-1 py-0.5 text-left hover:bg-slate-50"
                  title={c.snippet ?? undefined}
                >
                  <span className="shrink-0 font-mono text-[10px] text-sky-700 group-hover:underline">{c.doc_id}</span>
                  <span className="min-w-0 flex-1 truncate text-[11px] text-slate-600">{c.title}</span>
                  {c.page != null && <span className="shrink-0 text-[10px] text-slate-400">p. {c.page}</span>}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {msg.tools.length > 0 && (
        <details className="group mt-1.5 text-[11px] text-slate-500">
          <summary className="cursor-pointer select-none list-none hover:text-slate-700">
            <span className="inline-block transition-transform group-open:rotate-90">▸</span> How I found this ·{' '}
            {msg.tools.length} tool call{msg.tools.length === 1 ? '' : 's'}:{' '}
            <span className="font-mono">{msg.tools.map((t) => t.name).join(' → ')}</span>
          </summary>
          <ol className="mt-1 space-y-1 border-l-2 border-slate-100 pl-3">
            {msg.tools.map((t, i) => (
              <li key={i}>
                <span className="font-mono font-medium text-slate-700">{t.name}</span>
                <code className="ml-1 break-all font-mono text-[10px] text-slate-500">{JSON.stringify(t.args)}</code>
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  )
}

function CiteChip({ docId, citation, onClick }: { docId: string; citation?: Citation; onClick: () => void }) {
  const title = citation
    ? `${citation.title}${citation.page != null ? ` (p. ${citation.page})` : ''}${citation.snippet ? `\n\n${citation.snippet}` : ''}`
    : `Open ${docId}`
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      className={`mx-0.5 inline-flex items-center rounded border px-1 py-0 align-baseline font-mono text-[10.5px] leading-[1.4] no-underline ${
        citation
          ? 'border-sky-200 bg-sky-50 text-sky-800 hover:border-sky-400 hover:bg-sky-100'
          : 'border-slate-200 bg-slate-50 text-slate-600 hover:border-slate-400'
      }`}
    >
      {docId}
    </button>
  )
}
