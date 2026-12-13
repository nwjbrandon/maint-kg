// API client for the maint-kg backend. All calls go through the relative /api prefix,
// which is proxied (and stripped) by Vite in dev and nginx in production.

export const API_BASE = '/api'

// ---------- types ----------

export type Props = Record<string, unknown>

export interface GraphNode {
  id: string
  label: string
  labels: string[]
  name: string
  props: Props
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  type: string
  props: Props
}

export interface GraphData {
  nodes: GraphNode[]
  edges: GraphEdge[]
}

export interface Citation {
  doc_id: string
  title: string
  chunk_id?: string | null
  snippet?: string | null
  page?: number | null
}

export interface ToolCall {
  name: string
  args: Record<string, unknown>
}

export interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
}

export interface DocumentRef {
  doc_id: string
  title: string
  type: string
}

export interface NodeDetail {
  node: GraphNode
  neighbors: GraphData
  documents: DocumentRef[]
}

export interface DocumentChunk {
  id: string
  n: number
  section?: string | null
  page?: number | null
  text: string
}

export interface DocumentDetail {
  id: string
  title: string
  type: string
  path?: string | null
  chunks: DocumentChunk[]
}

export interface Stats {
  nodes?: number
  labels: Record<string, number>
  relationships: Record<string, number>
}

export interface Health {
  status: string
  neo4j: boolean
  llm: string
}

export type ChatEvent =
  | { type: 'token'; data: { text: string } }
  | { type: 'tool'; data: ToolCall }
  | { type: 'graph'; data: GraphData }
  | { type: 'citations'; data: Citation[] }
  | { type: 'error'; data: { message: string } }
  | { type: 'done'; data: Record<string, never> }

// ---------- plain JSON endpoints ----------

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { signal, headers: { Accept: 'application/json' } })
  if (!res.ok) {
    let detail = ''
    try {
      const body = await res.json()
      detail = typeof body?.detail === 'string' ? body.detail : JSON.stringify(body)
    } catch {
      /* ignore */
    }
    throw new Error(`${res.status} ${res.statusText}${detail ? `: ${detail}` : ''}`)
  }
  return (await res.json()) as T
}

export const getNode = (id: string, signal?: AbortSignal) =>
  getJson<NodeDetail>(`/node/${encodeURIComponent(id)}`, signal)

export const getDocument = (id: string, signal?: AbortSignal) =>
  getJson<DocumentDetail>(`/document/${encodeURIComponent(id)}`, signal)

export const getExplore = (signal?: AbortSignal) => getJson<GraphData>('/explore', signal)
export const getStats = (signal?: AbortSignal) => getJson<Stats>('/stats', signal)
export const getHealth = (signal?: AbortSignal) => getJson<Health>('/health', signal)

// ---------- SSE ----------

export interface RawSseEvent {
  event: string
  data: string
}

/**
 * Incremental Server-Sent-Events parser. Feed it decoded text chunks; it returns
 * every complete event (terminated by a blank line). Handles CRLF/CR line endings,
 * multi-line `data:` fields, comments, and events split across chunks.
 */
export class SseParser {
  private buffer = ''

  push(chunk: string): RawSseEvent[] {
    this.buffer += chunk
    // Normalise line endings so the blank-line separator is always "\n\n".
    // A trailing lone "\r" may be the first half of "\r\n", so keep it in the buffer.
    let keepCr = false
    if (this.buffer.endsWith('\r')) {
      this.buffer = this.buffer.slice(0, -1)
      keepCr = true
    }
    this.buffer = this.buffer.replace(/\r\n?/g, '\n')
    const events: RawSseEvent[] = []
    let idx: number
    while ((idx = this.buffer.indexOf('\n\n')) !== -1) {
      const block = this.buffer.slice(0, idx)
      this.buffer = this.buffer.slice(idx + 2)
      const ev = parseBlock(block)
      if (ev) events.push(ev)
    }
    if (keepCr) this.buffer += '\r'
    return events
  }

  /** Flush whatever is left when the stream ends (a final event without trailing blank line). */
  flush(): RawSseEvent[] {
    const rest = this.buffer.replace(/\r\n?/g, '\n').trim()
    this.buffer = ''
    if (!rest) return []
    const ev = parseBlock(rest)
    return ev ? [ev] : []
  }
}

function parseBlock(block: string): RawSseEvent | null {
  let event = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
  }
  if (data.length === 0 && event === 'message') return null
  return { event, data: data.join('\n') }
}

function toChatEvent(raw: RawSseEvent): ChatEvent | null {
  let data: unknown = {}
  if (raw.data) {
    try {
      data = JSON.parse(raw.data)
    } catch {
      // Tolerate a plain-text token payload.
      if (raw.event === 'token') data = { text: raw.data }
      else return null
    }
  }
  switch (raw.event) {
    case 'token': {
      const d = data as { text?: unknown }
      return { type: 'token', data: { text: typeof d?.text === 'string' ? d.text : '' } }
    }
    case 'tool': {
      const d = data as Partial<ToolCall>
      return { type: 'tool', data: { name: String(d?.name ?? 'tool'), args: (d?.args as Record<string, unknown>) ?? {} } }
    }
    case 'graph': {
      const d = data as Partial<GraphData>
      return { type: 'graph', data: { nodes: d?.nodes ?? [], edges: d?.edges ?? [] } }
    }
    case 'citations':
      return { type: 'citations', data: Array.isArray(data) ? (data as Citation[]) : [] }
    case 'error': {
      const d = data as { message?: unknown }
      return { type: 'error', data: { message: String(d?.message ?? 'Unknown error') } }
    }
    case 'done':
      return { type: 'done', data: {} }
    default:
      return null
  }
}

/**
 * POST /chat and stream the SSE response, calling onEvent for each parsed event.
 * Resolves when the stream ends; rejects on network / HTTP errors (not on abort).
 */
export async function streamChat(
  messages: ChatMessage[],
  sessionId: string,
  onEvent: (ev: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_BASE}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ messages, session_id: sessionId }),
    signal,
  })
  if (!res.ok || !res.body) {
    let detail = ''
    try {
      detail = await res.text()
    } catch {
      /* ignore */
    }
    throw new Error(`Chat request failed: ${res.status} ${res.statusText}${detail ? ` – ${detail.slice(0, 300)}` : ''}`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  const parser = new SseParser()
  const emit = (raws: RawSseEvent[]) => {
    for (const raw of raws) {
      const ev = toChatEvent(raw)
      if (ev) onEvent(ev)
    }
  }
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      emit(parser.push(decoder.decode(value, { stream: true })))
    }
    emit(parser.push(decoder.decode()))
    emit(parser.flush())
  } finally {
    reader.releaseLock()
  }
}

// ---------- helpers ----------

/** Timestamp (ms) for time-filterable event nodes, or null. */
export function eventTime(node: GraphNode): number | null {
  const p = node.props ?? {}
  let raw: unknown
  if (node.label === 'Incident' || node.label === 'Alarm') raw = p.ts
  else if (node.label === 'WorkOrder') raw = p.opened ?? p.closed
  else return null
  if (typeof raw !== 'string' && typeof raw !== 'number') return null
  const t = new Date(raw).getTime()
  return Number.isFinite(t) ? t : null
}

/** Merge b into a, de-duplicating nodes and edges by id (b's props win). */
export function mergeGraphs(a: GraphData, b: GraphData): GraphData {
  const nodes = new Map(a.nodes.map((n) => [n.id, n]))
  for (const n of b.nodes) nodes.set(n.id, { ...nodes.get(n.id), ...n })
  const edges = new Map(a.edges.map((e) => [e.id, e]))
  for (const e of b.edges) edges.set(e.id, e)
  return { nodes: [...nodes.values()], edges: [...edges.values()] }
}
