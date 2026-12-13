import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import CytoscapeComponent from 'react-cytoscapejs'
import cytoscape from 'cytoscape'
import fcose from 'cytoscape-fcose'
import type { GraphData } from '../api'
import { eventTime } from '../api'
import { colorFor } from '../colors'
import Legend from './Legend'

cytoscape.use(fcose)

export type LayoutName = 'fcose' | 'breadthfirst' | 'concentric' | 'cose'

interface Props {
  data: GraphData
  /** Whether this pane is currently visible (used to resize/fit after being hidden). */
  active: boolean
  defaultLayout?: LayoutName
  selectedId: string | null
  onSelect: (id: string | null) => void
  /** Fetch neighbours for a node and merge them into `data` (owned by the parent). */
  onExpand: (id: string) => Promise<void>
  emptyMessage?: React.ReactNode
  loading?: boolean
}

const NODE_SIZE: Record<string, number> = {
  Site: 38,
  Level: 30,
  AHU: 30,
  Zone: 24,
  Incident: 22,
  FailureMode: 22,
  SOP: 24,
  Vendor: 24,
  Point: 12,
  Chunk: 12,
  SOPStep: 14,
}

const STYLESHEET: cytoscape.StylesheetJsonBlock[] = [
  {
    selector: 'node',
    style: {
      'background-color': 'data(color)',
      label: 'data(display)',
      width: 'data(size)',
      height: 'data(size)',
      'font-size': 9,
      'font-family': 'Inter, ui-sans-serif, system-ui, sans-serif',
      color: '#334155',
      'text-valign': 'bottom',
      'text-halign': 'center',
      'text-margin-y': 3,
      'text-outline-color': '#ffffff',
      'text-outline-width': 2,
      'text-max-width': '110px',
      'text-wrap': 'ellipsis',
      'border-width': 1,
      'border-color': '#ffffff',
      'overlay-opacity': 0,
    },
  },
  { selector: 'node.nolabel', style: { label: '' } },
  { selector: 'node:selected, node.selected', style: { 'border-width': 3, 'border-color': '#0f172a' } },
  { selector: 'node.expanding', style: { 'border-width': 3, 'border-color': '#f59e0b', 'border-style': 'dashed' } },
  {
    selector: 'edge',
    style: {
      width: 1.2,
      'line-color': '#cbd5e1',
      'target-arrow-color': '#cbd5e1',
      'target-arrow-shape': 'triangle',
      'arrow-scale': 0.7,
      'curve-style': 'bezier',
      label: 'data(elabel)',
      'font-size': 7,
      color: '#64748b',
      'text-rotation': 'autorotate',
      'text-background-color': '#ffffff',
      'text-background-opacity': 0.85,
      'text-background-padding': '1px',
      'overlay-opacity': 0,
    },
  },
  { selector: 'edge.nolabel', style: { label: '' } },
  {
    selector: 'edge[type = "ROOT_CAUSE"]',
    style: { 'line-color': '#e11d48', 'target-arrow-color': '#e11d48', width: 1.8 },
  },
  { selector: 'edge[provenance = "inferred"]', style: { 'line-style': 'dashed', 'line-dash-pattern': [5, 3] } },
  { selector: 'edge[type = "PRECEDED"]', style: { 'line-color': '#f59e0b', 'target-arrow-color': '#f59e0b' } },
  { selector: 'edge:selected', style: { 'line-color': '#0f172a', 'target-arrow-color': '#0f172a', width: 2.2 } },
  { selector: '.hidden', style: { display: 'none' } },
]

function layoutOptions(name: LayoutName, randomize: boolean, roots: string[]): cytoscape.LayoutOptions {
  switch (name) {
    case 'fcose':
      return {
        name: 'fcose',
        quality: 'default',
        randomize,
        animate: !randomize,
        animationDuration: 400,
        nodeRepulsion: () => 6500,
        idealEdgeLength: () => 70,
        nodeSeparation: 60,
        padding: 30,
        fit: true,
      } as unknown as cytoscape.LayoutOptions
    case 'breadthfirst':
      return {
        name: 'breadthfirst',
        directed: false,
        spacingFactor: 1.1,
        padding: 30,
        roots: roots.length ? roots : undefined,
        animate: false,
      }
    case 'concentric':
      return { name: 'concentric', padding: 30, minNodeSpacing: 12, animate: false }
    case 'cose':
      return { name: 'cose', padding: 30, animate: false, randomize }
  }
}

const DAY = 86_400_000
const fmtDate = (t: number) => new Date(t).toISOString().slice(0, 10)

export default function GraphPane({
  data,
  active,
  defaultLayout = 'fcose',
  selectedId,
  onSelect,
  onExpand,
  emptyMessage,
  loading,
}: Props) {
  const cyRef = useRef<cytoscape.Core | null>(null)
  const prevIds = useRef<Set<string>>(new Set())
  const anchorRef = useRef<string | null>(null)
  const onSelectRef = useRef(onSelect)
  const onExpandRef = useRef(onExpand)
  onSelectRef.current = onSelect
  onExpandRef.current = onExpand

  const [layoutName, setLayoutName] = useState<LayoutName>(defaultLayout)
  const [hiddenTypes, setHiddenTypes] = useState<Set<string>>(new Set())
  const [unlabelledTypes, setUnlabelledTypes] = useState<Set<string>>(new Set(['Point', 'Chunk']))
  const [edgeLabels, setEdgeLabels] = useState(true)
  const [expanding, setExpanding] = useState<string | null>(null)
  const [expandError, setExpandError] = useState<string | null>(null)

  // ----- elements -----
  const elements = useMemo<cytoscape.ElementDefinition[]>(() => {
    const ids = new Set(data.nodes.map((n) => n.id))
    const nodes = data.nodes.map((n) => ({
      group: 'nodes' as const,
      data: {
        id: n.id,
        kind: n.label,
        display: n.name || n.id,
        color: colorFor(n.label),
        size: NODE_SIZE[n.label] ?? 18,
      },
    }))
    const seen = new Set<string>()
    const edges = data.edges
      .filter((e) => ids.has(e.source) && ids.has(e.target))
      .filter((e) => (seen.has(e.id) ? false : (seen.add(e.id), true)))
      .map((e) => {
        const gap = e.props?.gap_days
        const elabel = gap !== undefined && gap !== null ? `${e.type} (${gap}d)` : e.type
        return {
          group: 'edges' as const,
          data: {
            id: `e:${e.id}`,
            source: e.source,
            target: e.target,
            type: e.type,
            elabel,
            provenance: typeof e.props?.provenance === 'string' ? e.props.provenance : '',
          },
        }
      })
    return [...nodes, ...edges]
  }, [data])

  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const n of data.nodes) c[n.label] = (c[n.label] ?? 0) + 1
    return c
  }, [data])

  // ----- time range for event nodes -----
  const eventTimes = useMemo(() => {
    const m = new Map<string, number>()
    for (const n of data.nodes) {
      const t = eventTime(n)
      if (t !== null) m.set(n.id, t)
    }
    return m
  }, [data])

  const range = useMemo(() => {
    if (eventTimes.size === 0) return null
    let min = Infinity
    let max = -Infinity
    for (const t of eventTimes.values()) {
      min = Math.min(min, t)
      max = Math.max(max, t)
    }
    min = Math.floor(min / DAY) * DAY
    max = Math.ceil((max + 1) / DAY) * DAY
    return { min, max }
  }, [eventTimes])

  // The selected window is keyed to the range it was chosen for, so a new graph
  // (different range) starts unfiltered without waiting for an effect.
  const rangeKey = range ? `${range.min}-${range.max}` : ''
  const [win, setWin] = useState<{ key: string; value: [number, number] } | null>(null)
  const window_: [number, number] | null = range
    ? win && win.key === rangeKey
      ? win.value
      : [range.min, range.max]
    : null
  const setWindow = (value: [number, number]) => setWin({ key: rangeKey, value })

  // ----- layout -----
  const runLayout = useCallback(
    (randomize: boolean) => {
      const cy = cyRef.current
      if (!cy || cy.nodes().length === 0) return
      const all = cy.elements()
      const roots = cy.nodes('[kind = "Site"]').map((n) => n.id())
      all.layout(layoutOptions(layoutName, randomize, roots)).run()
    },
    [layoutName],
  )

  // ----- filters & classes (re-applied after every data change) -----
  useEffect(() => {
    const cy = cyRef.current
    if (!cy) return
    cy.batch(() => {
      cy.nodes().forEach((n) => {
        const kind = n.data('kind') as string
        let hide = hiddenTypes.has(kind)
        const t = eventTimes.get(n.id())
        if (!hide && t !== undefined && window_) hide = t < window_[0] || t > window_[1]
        n.toggleClass('hidden', hide)
        n.toggleClass('nolabel', unlabelledTypes.has(kind))
        n.toggleClass('selected', n.id() === selectedId)
        n.toggleClass('expanding', n.id() === expanding)
      })
      cy.edges().toggleClass('nolabel', !edgeLabels)
    })
  }, [data, hiddenTypes, unlabelledTypes, edgeLabels, window_?.[0], window_?.[1], eventTimes, selectedId, expanding]) // eslint-disable-line react-hooks/exhaustive-deps

  // After elements change: place new nodes near the expansion anchor and lay out.
  useEffect(() => {
    const cy = cyRef.current
    if (!cy) return
    const current = new Set(data.nodes.map((n) => n.id))
    const prev = prevIds.current
    const kept = [...current].filter((id) => prev.has(id)).length
    const incremental = kept > 0 && prev.size > 0
    if (incremental) {
      const anchor = anchorRef.current ? cy.getElementById(anchorRef.current) : null
      const center = anchor && anchor.nonempty() ? anchor.position() : { x: 0, y: 0 }
      cy.nodes().forEach((n) => {
        if (!prev.has(n.id())) {
          const a = Math.random() * Math.PI * 2
          const r = 40 + Math.random() * 40
          n.position({ x: center.x + Math.cos(a) * r, y: center.y + Math.sin(a) * r })
        }
      })
    }
    prevIds.current = current
    anchorRef.current = null
    if (current.size > 0) runLayout(!incremental || layoutName !== 'fcose')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data])

  // Re-run when the user picks a different layout algorithm.
  const firstLayout = useRef(true)
  useEffect(() => {
    if (firstLayout.current) {
      firstLayout.current = false
      return
    }
    runLayout(true)
  }, [runLayout])

  // ----- visibility changes -----
  useEffect(() => {
    if (!active) return
    const cy = cyRef.current
    if (!cy) return
    const id = requestAnimationFrame(() => {
      cy.resize()
      if (cy.nodes().length) cy.fit(undefined, 30)
    })
    return () => cancelAnimationFrame(id)
  }, [active])

  // ----- cytoscape instance wiring -----
  const bindCy = useCallback((cy: cytoscape.Core) => {
    if (cyRef.current === cy) return
    cyRef.current = cy
    cy.on('tap', 'node', (evt) => onSelectRef.current(evt.target.id()))
    cy.on('dbltap', 'node', async (evt) => {
      const id = evt.target.id() as string
      anchorRef.current = id
      setExpanding(id)
      setExpandError(null)
      try {
        await onExpandRef.current(id)
      } catch (err) {
        setExpandError(err instanceof Error ? err.message : String(err))
      } finally {
        setExpanding(null)
      }
    })
  }, [])

  const toggle = (set: Set<string>, key: string) => {
    const next = new Set(set)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    return next
  }

  const empty = data.nodes.length === 0

  return (
    <div className="relative flex h-full min-h-0 flex-col bg-white">
      {/* toolbar */}
      <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200 px-3 py-1.5">
        <ToolButton onClick={() => cyRef.current?.fit(undefined, 30)} disabled={empty} title="Fit graph to view">
          Fit
        </ToolButton>
        <ToolButton onClick={() => runLayout(true)} disabled={empty} title="Re-run layout">
          Re-layout
        </ToolButton>
        <select
          value={layoutName}
          onChange={(e) => setLayoutName(e.target.value as LayoutName)}
          className="h-6 rounded border border-slate-200 bg-white px-1 text-[11px] text-slate-600"
          title="Layout algorithm"
        >
          <option value="fcose">fCoSE</option>
          <option value="breadthfirst">Hierarchy</option>
          <option value="concentric">Concentric</option>
          <option value="cose">CoSE</option>
        </select>
        <label className="ml-1 flex items-center gap-1 text-[11px] text-slate-500">
          <input
            type="checkbox"
            className="h-3 w-3 accent-slate-600"
            checked={edgeLabels}
            onChange={(e) => setEdgeLabels(e.target.checked)}
          />
          Edge labels
        </label>
        <div className="ml-auto flex items-center gap-2 text-[11px] text-slate-400">
          {expanding && <span className="text-amber-600">Expanding…</span>}
          {expandError && (
            <span className="max-w-[16rem] truncate text-red-600" title={expandError}>
              Expand failed: {expandError}
            </span>
          )}
          {!empty && (
            <span>
              {data.nodes.length} nodes · {data.edges.length} edges
            </span>
          )}
          {!empty && <span className="hidden xl:inline">· double-click to expand</span>}
        </div>
      </div>

      {/* canvas */}
      <div className="relative min-h-0 flex-1">
        <CytoscapeComponent
          elements={elements}
          stylesheet={STYLESHEET}
          cy={bindCy}
          style={{ width: '100%', height: '100%' }}
          minZoom={0.1}
          maxZoom={4}
          wheelSensitivity={0.3}
          boxSelectionEnabled={false}
        />
        {empty && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center p-6 text-center text-sm text-slate-400">
            {loading ? 'Loading graph…' : (emptyMessage ?? 'No graph yet.')}
          </div>
        )}
        <div className="pointer-events-none absolute right-2 top-2 bottom-2 flex flex-col items-end">
          <Legend
            counts={counts}
            hiddenTypes={hiddenTypes}
            unlabelledTypes={unlabelledTypes}
            onToggleType={(l) => setHiddenTypes((s) => toggle(s, l))}
            onToggleLabel={(l) => setUnlabelledTypes((s) => toggle(s, l))}
          />
        </div>
      </div>

      {/* time slider */}
      {range && window_ && (
        <TimeSlider
          min={range.min}
          max={range.max}
          value={window_}
          onChange={setWindow}
          count={[...eventTimes.values()].filter((t) => t >= window_[0] && t <= window_[1]).length}
          total={eventTimes.size}
        />
      )}
    </div>
  )
}

function ToolButton(props: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      {...props}
      className="h-6 rounded border border-slate-200 bg-white px-2 text-[11px] font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-40"
    />
  )
}

function TimeSlider({
  min,
  max,
  value,
  onChange,
  count,
  total,
}: {
  min: number
  max: number
  value: [number, number]
  onChange: (v: [number, number]) => void
  count: number
  total: number
}) {
  const span = Math.max(max - min, DAY)
  const pct = (t: number) => ((t - min) / span) * 100
  const full = value[0] === min && value[1] === max
  return (
    <div className="flex items-center gap-3 border-t border-slate-200 px-3 py-1.5 text-[11px] text-slate-500">
      <span className="shrink-0 font-medium text-slate-600" title="Filters Incident, WorkOrder and Alarm nodes by date">
        Events
      </span>
      <span className="w-[4.8rem] shrink-0 tabular-nums">{fmtDate(value[0])}</span>
      <div className="range-dual min-w-[8rem] flex-1">
        <div className="track" />
        <div className="track-fill" style={{ left: `${pct(value[0])}%`, width: `${pct(value[1]) - pct(value[0])}%` }} />
        <input
          type="range"
          min={min}
          max={max}
          step={DAY}
          value={value[0]}
          aria-label="From date"
          onChange={(e) => onChange([Math.min(Number(e.target.value), value[1]), value[1]])}
        />
        <input
          type="range"
          min={min}
          max={max}
          step={DAY}
          value={value[1]}
          aria-label="To date"
          onChange={(e) => onChange([value[0], Math.max(Number(e.target.value), value[0])])}
        />
      </div>
      <span className="w-[4.8rem] shrink-0 text-right tabular-nums">{fmtDate(value[1])}</span>
      <span className="shrink-0 tabular-nums text-slate-400">
        {count}/{total}
      </span>
      <button
        type="button"
        disabled={full}
        onClick={() => onChange([min, max])}
        className="shrink-0 text-slate-500 hover:text-slate-800 disabled:opacity-30"
      >
        Reset
      </button>
    </div>
  )
}
