# AWS stack

`template.yaml` describes the cloud side of the agent: one Python 3.12 Lambda behind an HTTP API, DynamoDB tables for findings and runs, a role scoped to those resource ARNs, and a $10 monthly budget alert. Status: **not deployed yet.**

| Route | Behaviour |
| --- | --- |
| `GET /findings` | Lists stored findings through a field allowlist. An empty table returns `{"findings": []}`. |
| `POST /runs` | Not implemented yet (501). |
| `POST /findings/{id}/decisions` | Not implemented yet (501). |

Anything else returns 404. There is no correction route: the cloud path never posts to the ledger.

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
```

The budget email is a deploy-time parameter and is not stored in `samconfig.toml`. Credentials stay on the developer profile; in Lambda they come from the function role. The template sets no keys and no `AWS_PROFILE`.

## Rules the template keeps

- Every IAM resource is a specific ARN: the Bedrock inference profile and foundation model, the two tables, the `listing` index, and this function's log streams. No `Resource: "*"`, no `dynamodb:Scan`, no managed policies.
- Listing is a `Query` on the `listing` index (`listPk = FINDING`).
- The API Gateway access log stays off, because a raw event can carry a request body. Function logs go through `redact.allow()` and keep only ids, account codes, minor units, currency, decision, model id, and guardrail action.
- The API has no authentication. Delete the stack with `sam delete --stack-name ledgerpilot` when it is not in use.
