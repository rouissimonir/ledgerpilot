# Used by `sam build` (BuildMethod: makefile). The package and the bundled snapshot go on the zip
# root next to httpx. boto3 comes from the Lambda runtime, and LangGraph is not shipped.
HTTPX_VERSION ?= 0.29.0

build-AgentFunction:
	python3 -m pip install --quiet --target "$(ARTIFACTS_DIR)" "httpx==$(HTTPX_VERSION)"
	mkdir -p "$(ARTIFACTS_DIR)/ledgerpilot_agent"
	cp src/ledgerpilot_agent/*.py "$(ARTIFACTS_DIR)/ledgerpilot_agent/"
	cp evals/fixtures/snapshot-v1.json "$(ARTIFACTS_DIR)/ledgerpilot_agent/snapshot-v1.json"
