.PHONY: run test dashboard

run:
	docker build -t sentinel:demo .
	docker run --rm -p 8000:8000 sentinel:demo

test:
	uv run pytest
	uv run ruff check .
	uv run mypy src

dashboard:
	cd dashboard && npm ci && npm run dev
