# Convenience wrapper around the Python tool.  `make demo` is the two-minute
# version of the story: analyse, generate, build, measure, report.

PYTHON ?= python3
SET    ?= examples/drone-flight-control.toml
OUT    ?= rtscope-run

.PHONY: help test demo analyze report clean

help:
	@echo "make test      run the test suite (94 tests)"
	@echo "make demo      analyse, build and measure $(SET) on this host"
	@echo "make analyze   analysis table for $(SET)"
	@echo "make report    re-render $(OUT)/report.html from $(OUT)/measure.csv"
	@echo "make clean     remove $(OUT) and caches"

test:
	$(PYTHON) -m pytest

demo:
	$(PYTHON) -m rtscope run $(SET) --out $(OUT)

analyze:
	$(PYTHON) -m rtscope analyze $(SET)

report:
	$(PYTHON) -m rtscope report $(SET) $(OUT)/measure.csv -o $(OUT)/report.html \
		--markdown $(OUT)/report.md

clean:
	rm -rf $(OUT) .pytest_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
