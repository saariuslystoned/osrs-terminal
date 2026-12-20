.PHONY: test test-py test-plugin live-check

PYTHON ?= python3
GRADLE ?= gradle

test: test-py test-plugin

test-py:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

test-plugin:
	$(GRADLE) -p plugin test jar

live-check:
	./bin/osrs-term status --json
	./bin/osrs-term look --no-color
