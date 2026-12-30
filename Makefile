PY ?= python3
export PYTHONPATH := src

.PHONY: all test eval chat demo probe try-live eval-live
all: test eval
test:        ## unit, scenario and mutation tests
	$(PY) -m pytest -q
eval:        ## run the 20 simulated guards, apply the release gate, write reports/
	$(PY) -m calloff_agent eval
chat:        ## play the guard yourself
	$(PY) -m calloff_agent chat
demo:        ## the same conversation in a browser, at http://localhost:8000 (downloads Pyodide)
	$(PY) scripts/build_demo.py --serve
probe:       ## send adversarial messages and print what happened
	$(PY) scripts/probe.py
try-live:    ## smoke test: five messages on a live model (needs an API key, costs under a cent)
	$(PY) -m calloff_agent try-live
eval-live: test   ## the scenarios and 130 labeled messages on a live model (needs an API key)
	$(PY) -m calloff_agent eval-live $(ARGS)
