.PHONY: dev serve test lint typecheck perf build-frontend build-frontend-to test-frontend e2e ci
dev:            ## backend with dev routes + vite dev server
	PAPERPATH_DEV=1 uv run paperpath serve & cd frontend && npm run dev
serve:
	uv run paperpath serve
test:
	uv run pytest
lint:
	uv run ruff check backend tests && uv run ruff format --check backend tests
typecheck:
	uv run mypy backend/paperpath
perf:
	uv run pytest tests/perf -m perf -p no:randomly
build-frontend:
	cd frontend && npm run build && cp -R dist/. ../backend/paperpath/static/
# a build for scenario servers only (PAPERPATH_STATIC_DIR=$(OUT)): the running app's static/ is untouched
build-frontend-to:
	@test -n "$(OUT)" || (echo "usage: make build-frontend-to OUT=<dir>" && exit 1)
	cd frontend && npx tsc --noEmit && npx vite build --outDir "$(OUT)" --emptyOutDir
test-frontend:
	cd frontend && npm test -- --run
e2e:
	cd frontend && npx playwright test
ci: lint typecheck test perf test-frontend
