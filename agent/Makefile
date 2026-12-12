# Used by `sam build` (BuildMethod: makefile). The package goes on the zip root; boto3 comes
# from the Lambda runtime, and LangGraph is not shipped.
build-AgentFunction:
	mkdir -p "$(ARTIFACTS_DIR)/ledgerpilot_agent"
	cp src/ledgerpilot_agent/*.py "$(ARTIFACTS_DIR)/ledgerpilot_agent/"
