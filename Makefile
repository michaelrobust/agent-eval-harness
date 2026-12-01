PY ?= .venv/bin/python
CHAMPION ?= 1.3.0

setup:
	python3 -m venv .venv && $(PY) -m pip install -r requirements.txt

test:
	$(PY) -m pytest -q tests

demo:
	$(PY) -m evalgate run --prompt $(CHAMPION) --model claude-haiku-5-5 --mode replay

review:
	$(PY) -m evalgate review $(RUN)

report:
	$(PY) -m evalgate.report
