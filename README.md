# aws-bedrock-data-agent

[![ci](https://github.com/RkSinghDeo/aws-bedrock-data-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/RkSinghDeo/aws-bedrock-data-agent/actions/workflows/ci.yml)

> **Result:** Natural language interface to an Apache Iceberg data lakehouse — business users ask questions in plain English, the Bedrock Agent generates and executes Athena SQL automatically.

Amazon Bedrock Agent (Claude 3.5 Sonnet) + Athena action group + Iceberg Gold layer. CDK v2 deployment. Input validation via pre-processing Lambda. Fully serverless — zero infrastructure to manage.

---

## The Problem

Data analysts and business users need to query the Gold layer of an Iceberg lakehouse without knowing SQL or Athena table names. Building a traditional BI tool requires months of work and a persistent server. This agent provides an always-on NL2SQL interface for ~$0.01 per query with zero servers.

---

## Architecture

```mermaid
graph LR
    USER[Business User\nSlack · Web UI · API] -->|natural language question| AGENT[Amazon Bedrock Agent\nClaude 3.5 Sonnet]
    AGENT -->|pre-processing| PREP[Lambda\nAgent Preprocessor\ninput validation]
    AGENT -->|action group| EXEC[Lambda\nAthena Executor\nrun_sql_query · list_tables · describe_table]
    EXEC -->|StartQueryExecution| ATHENA[Amazon Athena\nbedrock-agent-queries workgroup]
    ATHENA -->|reads| ICEBERG[(S3 Iceberg\nGold Layer\nfct_daily_revenue · fct_pipeline_health)]
    ATHENA -->|results| S3R[(S3\nQuery Results\nTTL: 1 day)]
    EXEC -->|structured results| AGENT
    AGENT -->|plain-English answer| USER
```

---

## Example Conversations

```
User: What was our total revenue last month?

Agent: Based on the fct_daily_revenue table, your total revenue for April 2025
       was $2,847,392.15 across 14,203 orders — up 12.3% vs March 2025.

---

User: Which product categories had the highest refund rates last week?

Agent: [executes: SELECT category, COUNT(*) refunds, ... FROM gold.fct_revenue WHERE ...]
       Top refund categories for May 3–9, 2025:
       1. Electronics: 4.2% refund rate (312 refunds / $89K)
       2. Apparel: 3.8% refund rate (...)
       ...
```

---

## Action Group API

| Operation | Method | Description |
|-----------|--------|-------------|
| `run_sql_query` | POST | Execute a SELECT query; returns rows as JSON |
| `list_tables` | GET | List all tables in the Gold database |
| `describe_table` | GET | Return column names and types for a table |

All write operations (INSERT, UPDATE, DELETE, DROP) are blocked by the executor Lambda.

---

## Repository Structure

```
aws-bedrock-data-agent/
├── app.py                                  # CDK app entry
├── infrastructure/
│   └── stacks/
│       └── agent_stack.py                  # Bedrock Agent · Lambdas · Athena · S3 · IAM
├── lambdas/
│   ├── athena_executor/
│   │   └── handler.py                      # Action group handler (NL2SQL execution)
│   └── agent_preprocessor/
│       └── handler.py                      # Pre-processing hook (input validation)
├── tests/
│   └── unit/
│       └── test_agent.py                   # pytest — SQL validation, response envelopes
└── pyproject.toml
```

---

## Quick Start

Run the checks locally (no AWS account needed). These are the same steps CI runs:

```bash
pip install -r requirements-dev.txt
ruff check .
pytest -q
python app.py   # cdk synth, writes the template to cdk.out/
```

To deploy:

```bash
pip install poetry && poetry install

# Enable Claude 3.5 Sonnet model access in AWS Console → Bedrock → Model access
# Then deploy:
cdk deploy --context account=ACCOUNT_ID

# CDK outputs the Agent ID and LIVE alias ID.
# Test via AWS Console → Bedrock → Agents → DataLakehouseAgent → Test
```

---

## Cost Profile

| Resource | Per query |
|----------|-----------|
| Bedrock Claude 3.5 Sonnet | ~$0.003 input + ~$0.015 output |
| Lambda (athena_executor) | ~$0.00001 |
| Athena query | ~$0.005 per 5 GB scanned (Iceberg partition pruning keeps it low) |
| **Total per query** | **~$0.02–0.05** |

Bedrock Agent has no idle cost — you pay only per conversation turn.

---

## Tech Stack

AWS CDK v2 · Amazon Bedrock Agents · Claude 3.5 Sonnet · Amazon Athena · Apache Iceberg · AWS Lambda · Amazon S3 · Python 3.12 · Poetry · pytest
