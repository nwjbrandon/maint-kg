.PHONY: help up down neo4j install data generate kg schema api web test typecheck eval eval-extraction eval-qa questions dump restore demo diagrams reset

API ?= http://localhost:8000

help:          ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

up:            ## start Neo4j, API (:8000) and web (:5173) in Docker
	docker compose up -d --build --wait

down:
	docker compose down

neo4j:         ## start only Neo4j (browser :7474, bolt :7687)
	docker compose up -d --wait neo4j

install:       ## local dev deps (Python via uv, web via npm)
	uv sync
	cd web && npm install

data:          ## download the open datasets (idempotent) and record the LBNL fault list
	uv run python scripts/download_data.py
	uv run python scripts/build_lbnl_faults.py

generate:      ## synthetic site + documents + ground truth (seed 42; --llm when an LLM is configured)
	uv run python scripts/generate_site.py --seed 42
	uv run python scripts/generate_docs.py --seed 42 $(if $(filter offline,$(shell uv run python -c "from kg import config;print(config.llm_label())")),,--llm)

schema:        ## apply constraints and the vector index
	uv run kg schema

kg:            ## run the whole ingestion pipeline (stages 1-6); safe to re-run
	uv run kg all

api:           ## FastAPI with reload on :8000 (local, outside Docker)
	uv run uvicorn api.main:app --port 8000 --reload --reload-dir api --reload-dir kg

web:           ## Vite dev server on :5173 (proxies /api to :8000)
	cd web && npm run dev

test:          ## unit tests (resolver, Cypher guard, linker rules, chunker)
	uv run pytest -q

typecheck:     ## frontend type check
	cd web && npx tsc --noEmit

questions:     ## rebuild eval/questions.yaml from the ground truth
	uv run python eval/build_questions.py

eval-extraction: ## extraction/linking scores + MaintIE -> eval/report.md
	uv run python eval/extraction_eval.py

eval-qa:       ## Q&A eval through /chat (API=$(API)) -> eval/report.md
	uv run python eval/qa_eval.py --api $(API)

eval: eval-extraction eval-qa

dump:          ## offline dump of the graph -> db/neo4j.dump (committed; stops Neo4j for a few seconds)
	@mkdir -p db
	docker compose stop neo4j
	docker compose run --rm --no-deps -v "$(CURDIR)/db:/dumps" neo4j neo4j-admin database dump neo4j --to-path=/dumps --overwrite-destination=true
	docker compose start neo4j
	@ls -lh db/neo4j.dump

restore:       ## load db/neo4j.dump into Neo4j (replaces the current graph)
	@test -f db/neo4j.dump || (echo "db/neo4j.dump not found; run make kg instead" && exit 1)
	docker compose stop neo4j
	docker compose run --rm --no-deps -v "$(CURDIR)/db:/dumps" neo4j neo4j-admin database load neo4j --from-path=/dumps --overwrite-destination=true
	docker compose start neo4j

demo:          ## first run without rebuilding anything: restore the dump, then start everything
	docker compose up -d --wait neo4j
	$(MAKE) restore
	docker compose up -d --build --wait

diagrams:      ## regenerate the SVG diagrams in docs/diagrams/
	uv run python docs/diagrams/gen_diagrams.py

reset:         ## delete every node in the graph
	uv run kg reset --yes
