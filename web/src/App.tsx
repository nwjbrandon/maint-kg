import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  getExplore,
  getHealth,
  getNode,
  getStats,
  mergeGraphs,
  type GraphData,
  type Health,
  type Stats,
} from './api'
import ChatPane from './components/ChatPane'
import GraphPane from './components/GraphPane'
import Inspector from './components/Inspector'
import type { DocTarget } from './components/DocumentViewer'

type Tab = 'chat' | 'explore'

const EMPTY: GraphData = { nodes: [], edges: [] }

export default function App() {
  const [tab, setTab] = useState<Tab>('chat')
  const [chatGraph, setChatGraph] = useState<GraphData>(EMPTY)
  const [exploreGraph, setExploreGraph] = useState<GraphData>(EMPTY)
  const [exploreState, setExploreState] = useState<'idle' | 'loading' | 'loaded' | 'error'>('idle')
  const [exploreError, setExploreError] = useState<string | null>(null)
  const [selected, setSelected] = useState<Record<Tab, string | null>>({ chat: null, explore: null })
  const [docTarget, setDocTarget] = useState<DocTarget | null>(null)
  const [inspectorCollapsed, setInspectorCollapsed] = useState(false)

  // ----- explore data (lazy) -----
  const loadExplore = useCallback(() => {
    setExploreState('loading')
    setExploreError(null)
    getExplore()
      .then((g) => {
        setExploreGraph(g)
        setExploreState('loaded')
      })
      .catch((e: unknown) => {
        setExploreError(e instanceof Error ? e.message : String(e))
        setExploreState('error')
      })
  }, [])

  useEffect(() => {
    if (tab === 'explore' && exploreState === 'idle') loadExplore()
  }, [tab, exploreState, loadExplore])

  // ----- selection / expansion -----
  const select = useCallback(
    (which: Tab) => (id: string | null) => {
      setSelected((s) => ({ ...s, [which]: id }))
      if (id) {
        setDocTarget(null)
        setInspectorCollapsed(false)
      }
    },
    [],
  )
  const selectChat = useMemo(() => select('chat'), [select])
  const selectExplore = useMemo(() => select('explore'), [select])

  const expand = useCallback(
    (which: Tab) => async (id: string) => {
      const detail = await getNode(id)
      const add: GraphData = { nodes: [detail.node, ...detail.neighbors.nodes], edges: detail.neighbors.edges }
      const setter = which === 'chat' ? setChatGraph : setExploreGraph
      setter((g) => mergeGraphs(g, add))
      setSelected((s) => ({ ...s, [which]: id }))
    },
    [],
  )
  const expandChat = useMemo(() => expand('chat'), [expand])
  const expandExplore = useMemo(() => expand('explore'), [expand])

  const openDoc = useCallback((docId: string, chunkId?: string | null) => {
    setDocTarget({ docId, chunkId: chunkId ?? null, nonce: Date.now() })
    setInspectorCollapsed(false)
  }, [])

  const onChatGraph = useCallback((g: GraphData) => {
    setChatGraph(g)
    setSelected((s) => ({ ...s, chat: null }))
  }, [])

  const currentGraph = tab === 'chat' ? chatGraph : exploreGraph
  const selectedId = selected[tab]
  const nodeHint = useMemo(
    () => (selectedId ? (currentGraph.nodes.find((n) => n.id === selectedId) ?? null) : null),
    [currentGraph, selectedId],
  )

  return (
    <div className="flex h-full flex-col">
      <Header tab={tab} onTab={setTab} />

      <main className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Chat (kept mounted so streams survive tab switches) */}
        <section
          className={`${tab === 'chat' ? 'flex' : 'hidden'} h-[70vh] min-h-0 flex-col border-b border-slate-200 lg:h-auto lg:w-[35%] lg:min-w-[320px] lg:max-w-[640px] lg:border-b-0 lg:border-r`}
        >
          <ChatPane onGraph={onChatGraph} onOpenDoc={openDoc} />
        </section>

        {/* Graph */}
        <section className="h-[65vh] min-h-0 min-w-0 flex-1 border-b border-slate-200 lg:h-auto lg:border-b-0">
          <div className={`${tab === 'chat' ? 'block' : 'hidden'} h-full`}>
            <GraphPane
              data={chatGraph}
              active={tab === 'chat'}
              defaultLayout="fcose"
              selectedId={selected.chat}
              onSelect={selectChat}
              onExpand={expandChat}
              emptyMessage="Ask a question: the subgraph behind the answer will appear here."
            />
          </div>
          {exploreState !== 'idle' && (
            <div className={`${tab === 'explore' ? 'block' : 'hidden'} h-full`}>
              {exploreState === 'error' ? (
                <div className="flex h-full flex-col items-center justify-center gap-2 bg-white p-6 text-center">
                  <div className="text-red-600">Could not load the asset hierarchy: {exploreError}</div>
                  <button
                    type="button"
                    onClick={loadExplore}
                    className="rounded border border-slate-300 px-2 py-1 text-[12px] hover:bg-slate-50"
                  >
                    Retry
                  </button>
                </div>
              ) : (
                <GraphPane
                  data={exploreGraph}
                  active={tab === 'explore'}
                  defaultLayout="fcose"
                  selectedId={selected.explore}
                  onSelect={selectExplore}
                  onExpand={expandExplore}
                  loading={exploreState === 'loading'}
                  emptyMessage="The asset hierarchy is empty."
                />
              )}
            </div>
          )}
        </section>

        {/* Inspector */}
        <aside
          className={`min-h-0 ${inspectorCollapsed ? 'h-10 lg:h-auto lg:w-9' : 'h-[70vh] lg:h-auto lg:w-[340px] xl:w-[380px]'} shrink-0`}
        >
          <Inspector
            collapsed={inspectorCollapsed}
            onToggle={() => setInspectorCollapsed((c) => !c)}
            selectedId={selectedId}
            nodeHint={nodeHint}
            onSelect={tab === 'chat' ? selectChat : selectExplore}
            onExpand={tab === 'chat' ? expandChat : expandExplore}
            docTarget={docTarget}
            onOpenDoc={openDoc}
            onCloseDoc={() => setDocTarget(null)}
          />
        </aside>
      </main>

      <StatsFooter />
    </div>
  )
}

function Header({ tab, onTab }: { tab: Tab; onTab: (t: Tab) => void }) {
  return (
    <header className="flex h-11 shrink-0 items-center gap-4 border-b border-slate-200 bg-white px-3">
      <div className="flex items-center gap-2">
        <img src="/favicon.svg" alt="" className="h-5 w-5" />
        <span className="text-[13px] font-semibold tracking-tight text-slate-900">Maint-KG</span>
        <span className="hidden text-[12px] text-slate-400 sm:inline">Facilities knowledge graph</span>
      </div>
      <nav className="flex rounded-md border border-slate-200 bg-slate-50 p-0.5" role="tablist">
        {(['chat', 'explore'] as const).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            onClick={() => onTab(t)}
            className={`rounded px-3 py-0.5 text-[12px] font-medium capitalize ${
              tab === t ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-800'
            }`}
          >
            {t}
          </button>
        ))}
      </nav>
      <div className="ml-auto">
        <HealthBadge />
      </div>
    </header>
  )
}

function HealthBadge() {
  const [health, setHealth] = useState<Health | null>(null)
  const [down, setDown] = useState(false)

  useEffect(() => {
    let alive = true
    const poll = () =>
      getHealth()
        .then((h) => {
          if (!alive) return
          setHealth(h)
          setDown(false)
        })
        .catch(() => alive && setDown(true))
    poll()
    const t = setInterval(poll, 30_000)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [])

  let color = 'bg-slate-300'
  let text = 'Connecting…'
  let title = ''
  if (down) {
    color = 'bg-red-500'
    text = 'API unreachable'
  } else if (health) {
    const llmOffline = !health.llm || health.llm === 'offline'
    const ok = health.status === 'ok' && health.neo4j
    color = !ok ? 'bg-red-500' : llmOffline ? 'bg-amber-500' : 'bg-emerald-500'
    text = !health.neo4j ? 'Neo4j down' : llmOffline ? 'LLM offline' : health.status === 'ok' ? 'Online' : health.status
    title = `status: ${health.status} · neo4j: ${health.neo4j ? 'up' : 'down'} · llm: ${health.llm}`
  }
  return (
    <div
      className="flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-600"
      title={title}
    >
      <span className={`h-2 w-2 rounded-full ${color}`} />
      <span>{text}</span>
      {health && health.llm && health.llm !== 'offline' && (
        <span className="hidden font-mono text-[10px] text-slate-400 md:inline">{health.llm}</span>
      )}
    </div>
  )
}

function StatsFooter() {
  const [stats, setStats] = useState<Stats | null>(null)
  useEffect(() => {
    getStats()
      .then(setStats)
      .catch(() => setStats(null))
  }, [])
  if (!stats) return <footer className="h-6 shrink-0 border-t border-slate-200 bg-white" />
  const sum = (o: Record<string, number>) => Object.values(o).reduce((a, b) => a + (Number(b) || 0), 0)
  const top = (o: Record<string, number>) =>
    Object.entries(o)
      .sort((a, b) => b[1] - a[1])
      .map(([k, v]) => `${k} ${v.toLocaleString()}`)
  return (
    <footer className="flex h-6 shrink-0 items-center gap-3 overflow-hidden whitespace-nowrap border-t border-slate-200 bg-white px-3 text-[10.5px] text-slate-400">
      <span className="font-medium text-slate-500" title={top(stats.labels).join('\n')}>
        {(stats.nodes ?? sum(stats.labels)).toLocaleString()} nodes
      </span>
      <span className="font-medium text-slate-500" title={top(stats.relationships).join('\n')}>
        {sum(stats.relationships).toLocaleString()} relationships
      </span>
      <span className="truncate">{top(stats.labels).join(' · ')}</span>
    </footer>
  )
}
