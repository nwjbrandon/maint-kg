# Frontend

`web/`: Vite 8, React 19, TypeScript 7, Tailwind 4 (+ typography), Cytoscape.js through
`react-cytoscapejs` with the fCoSE layout, and `react-markdown` + `remark-gfm` for answers.

| Chat | Document viewer |
|---|---|
| ![Chat](images/chat.png) | ![Document viewer opened from a citation](images/document.png) |

## Layout

Two tabs, **Chat** and **Explore**. Below them, three panes: chat (or nothing in Explore), graph,
and a collapsible inspector. The header shows the `/health` badge with the active LLM. The footer
shows node and relationship counts from `/stats`.

| Part | Behaviour |
|---|---|
| **Chat** (`ChatPane.tsx`) | Answers stream as Markdown. `[DOC-…]`, `[WO-…]` and `[A, B]` citations become chips that open the document viewer at the cited chunk. A Sources list sits under each answer. A live "Searching graph…: tool" status and a collapsible "How I found this" trace show the tool calls. Six example questions; Stop and New conversation. `session_id` is kept in sessionStorage |
| **Graph** (`GraphPane.tsx`) | Each answer's `graph` event is merged into the pane. Nodes are coloured by label (`colors.ts`). Edge labels are on, and PRECEDED shows `gap_days`. Inferred edges are dashed and ROOT_CAUSE is red. Toolbar: Fit, Re-layout, a layout picker (fCoSE, hierarchy, concentric, CoSE) and an edge-label toggle. A dual-thumb date slider filters Incident, WorkOrder and Alarm nodes. Click selects a node; double-click expands it through `/node/{id}` |
| **Legend** (`Legend.tsx`) | Per-label counts. Click a label to hide that type; the checkbox toggles its text labels (Point and Chunk labels are off by default) |
| **Inspector** (`Inspector.tsx`) | Properties, linked documents, 1-hop neighbours, "Expand neighbours", and the embedded document viewer |
| **Document viewer** (`DocumentViewer.tsx`) | The document's chunks with section and page, scrolled to and highlighting the cited chunk. Work orders and alarms show their CSV row |
| **Explore** | Loads `/explore` once (site → levels → zones → equipment, 102 nodes) into a second graph with the same controls |

## Code map

| File | What it does |
|---|---|
| `src/api.ts` | Types; JSON fetchers (ids are `encodeURIComponent`-ed); an incremental SSE parser over `fetch` + `ReadableStream` (CRLF, multi-line `data:`, split chunks); `streamChat`, `mergeGraphs`, `eventTime` |
| `src/App.tsx` | Tabs, panes, shared graph state, selection, expansion |
| `src/colors.ts` | Label → colour |
| `src/components/*` | The panes above |

## Running

- **Dev:** `make web` (or `cd web && npm run dev`) on :5173. It proxies `/api` to
  `http://localhost:8000` and strips the prefix; override the target with `VITE_API_TARGET`.
- **Docker:** `web/Dockerfile` builds with node:24-alpine and serves with nginx. `web/nginx.conf`
  proxies `/api/` → `http://api:8000/` with `proxy_buffering off` and a 1 h read timeout, so
  SSE streams through.
- **Checks:** `make typecheck`; `npm run build` type-checks too.
