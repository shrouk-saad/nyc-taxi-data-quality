.PHONY: setup data test run all
setup:  ## install dependencies
	pip install -r requirements.txt
data:   ## download Q1 2024 trips + zone lookup (idempotent)
	python -m dq.download
test:   ## unit tests on synthetic data
	python -m pytest -q
run:    ## run checks + reconciliation, write reports/
	python -m dq.run
all: data test run
