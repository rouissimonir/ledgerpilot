# AWS stack

`template.yaml` describes the cloud side of the agent: one Python 3.12 Lambda behind an HTTP API, DynamoDB tables for findings and runs, a Bedrock guardrail, a role scoped to those resource ARNs, and a $10 monthly budget alert. Status: **not deployed yet**; the live Bedrock call from Lambda has not been run.

| Route | Behaviour |
| --- | --- |
| `GET /findings` | Lists stored findings through a field allowlist. An empty table returns `{"findings": []}`. |
| `POST /runs` | Scans the snapshot bundled in the zip (`evals/fixtures/snapshot-v1.json`), explains each finding through Bedrock Converse with the guardrail attached, and stores one run plus its findings as `PROPOSED`. Returns 201 with `runId` and the findings. A guardrail block, a failed call, or a sentence that cites another amount stores the template. |
| `POST /findings/{id}/decisions` | Body `{"decision": "APPROVED" \| "REJECTED", "actor": "..."}`. A conditional update on the stored row: 200 `{findingId, status, actor}`, 400 malformed, 404 unknown, 409 already decided. |

Anything else returns 404. There is no correction route: a cloud decision updates DynamoDB only and never writes to the ledger's Postgres. Status stops at `APPROVED` or `REJECTED`.

## Build and deploy

```bash
cd infra/aws
sam validate --lint
sam build
sam deploy --profile "$AWS_PROFILE" --region "$AWS_REGION" \
  --parameter-overrides "BudgetEmail=you@example.com"
API=$(aws cloudformation describe-stacks --stack-name ledgerpilot \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text --profile "$AWS_PROFILE")
curl -sS -D - "$API/findings"
curl -sS -X POST "$API/runs"
curl -sS -X POST "$API/findings/<findingId>/decisions" \
  -H 'content-type: application/json' -d '{"decision":"APPROVED","actor":"monir"}'
aws logs tail /aws/lambda/ledgerpilot-agent-api --since 10m --profile "$AWS_PROFILE"
```

The budget email is a deploy-time parameter and is not stored in `samconfig.toml`. Credentials stay on the developer profile; in Lambda they come from the function role. The template sets no keys and no `AWS_PROFILE`.

## Rules the template keeps

- Every IAM resource is a specific ARN: the Bedrock inference profile and foundation model, the guardrail, the two tables, the `listing` index, and this function's log streams. No `Resource: "*"`, no `dynamodb:Scan`, no managed policies.
- Listing is a `Query` on the `listing` index (`listPk = FINDING`).
- The API Gateway access log stays off, because a raw event can carry a request body. Function logs go through `redact.allow()` and keep only `runId`, `findingId`, `findingType`, `accountCodes`, `amountMinor`, `currency`, `decision`, `modelId`, and `guardrailAction`. The rationale is stored for the reviewer but never logged, and Converse trace stays off.
- The guardrail blocks names, emails, phone numbers, addresses, and US social security numbers in both directions, and denies the topic of posting or correcting a journal without a recorded approval. Its id and version reach the function through the environment.
- The zip carries the package, the snapshot, and httpx. boto3 comes from the Lambda runtime; LangGraph and the ledger client's correction path are not used.
- The API has no authentication. Delete the stack with `sam delete --stack-name ledgerpilot` when it is not in use.
