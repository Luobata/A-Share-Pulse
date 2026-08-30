.PHONY: install test lint doctor morning intraday close scheduler web

install:
	uv sync --extra dev

test:
	uv run pytest

lint:
	uv run ruff check .

doctor:
	uv run ashare-pulse doctor

morning:
	uv run ashare-pulse run morning

intraday:
	uv run ashare-pulse run intraday

close:
	uv run ashare-pulse run close

scheduler:
	uv run ashare-pulse scheduler

web:
	uv run ashare-pulse web
