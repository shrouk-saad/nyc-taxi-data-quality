.PHONY: setup data test run all lint
setup:  ## install dependencies
	pip install -r requirements.txt -r requirements-dev.txt
data:   ## download Q1 2024 trips + zone lookup (idempotent)
	python -m dq.download
test:   ## unit and end-to-end tests on synthetic data, with coverage
	python -m pytest -q --cov
run:    ## run checks + reconciliation, write reports/
	python -m dq.run
all: data test run
lint:   ## code style and common bug patterns (ruff)
	ruff check . && ruff format --check .
