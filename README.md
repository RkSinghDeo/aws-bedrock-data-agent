# aws-bedrock-data-agent

[![ci](https://github.com/RkSinghDeo/aws-bedrock-data-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/RkSinghDeo/aws-bedrock-data-agent/actions/workflows/ci.yml)

People who need numbers from the gold layer of a lakehouse usually don't know the Athena table names, and often don't write SQL. The usual answers are a BI tool someone has to build and keep running, or a queue of requests to the data team. This repo tries a third option: a Bedrock agent that takes a plain English question, looks up the tables, writes one read-only Athena query, runs it through a Lambda that checks the SQL first, and answers in words. Nothing runs between questions, so there is no server to keep up. The original estimate was about $0.01 per query (see the cost section).

The part I care most about is the Lambda in the middle. The model writes the SQL, so the SQL is untrusted input, and the Lambda is where it gets checked before Athena sees it.

## Architecture

```mermaid
flowchart LR
    U[User question] --> A[Bedrock agent<br/>Claude Sonnet 4.6<br/>us. inference profile]
    A -->|list_tables / describe_table / run_sql_query| L[Lambda athena_executor]
    L --> G{SQL guard}
    G -->|rejected| E[400 back to the agent<br/>with the reason]
    G -->|one read-only statement| W[Athena workgroup<br/>bedrock-agent-queries<br/>5 GB scan cutoff]
    W --> T[(gold database<br/>Iceberg tables on S3)]
    W --> R[(results bucket<br/>objects expire after 1 day)]
    L -->|up to 50 rows as JSON| A
    A --> U
    E --> A
```

What the guard in `lambdas/athena_executor/handler.py` does, in order:

1. Strips a trailing semicolon and refuses anything that still has one, so `SELECT 1;DROP TABLE x` is one statement too many.
2. Only lets the statement start with `SELECT`, `WITH`, `SHOW` or `DESCRIBE`.
3. Refuses `DROP`, `DELETE`, `INSERT`, `UPDATE`, `CREATE`, `ALTER`, `TRUNCATE`, `MERGE`, `GRANT` and `UNLOAD` anywhere, matched on word boundaries so a column like `drop_reason` still works.
4. Refuses the restricted tables (`pii`, `raw_credentials`, `payment_tokens`), including names like `pii_customers`, because `_` counts as a word character and a plain `\bpii\b` would miss it.

`list_tables` filters the restricted tables out of what the agent sees, and `describe_table` only takes a bare table name made of letters, digits and underscores before it goes into the `DESCRIBE` statement.

The stack in `infrastructure/stacks/agent_stack.py` creates the results bucket, the workgroup, the Lambda and its role, the agent with its OpenAPI action group, and a `LIVE` alias.

### The three operations

| Operation | Method | What it returns |
|-----------|--------|-----------------|
| `run_sql_query` | POST | The query, a row count and up to 50 rows |
| `list_tables` | GET | Table names in `gold`, restricted ones removed |
| `describe_table` | GET | Column names and types for one table |

### What a conversation looks like

This is a made-up sample to show the flow. The figures are not from a real run and no data ships with this repo.

```
User:  What was total revenue last month?

Agent: [list_tables, describe_table fct_daily_revenue, then
        run_sql_query: SELECT SUM(revenue) ... FROM fct_daily_revenue WHERE ...]
       Total revenue for April 2025 was $2,847,392.15 across 14,203 orders,
       up 12.3% on March.            <- sample numbers

User:  Which product categories had the highest refund rates last week?

Agent: [run_sql_query: SELECT category, COUNT(*) AS refunds, ... ]
       1. Electronics: 4.2% (312 refunds)     <- sample numbers
       2. Apparel: 3.8%
```

## Running it

The checks need no AWS account. They are the same steps CI runs:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
ruff check .
pytest -q          # 35 tests: SQL guard, restricted tables, response envelopes, model access
python app.py      # cdk synth into cdk.out/
```

Synth prints two warnings that `AWS::Bedrock::Agent` and `AWS::Bedrock::AgentAlias` are in maintenance mode. That is expected; see the next section.

To deploy, you need an account that has used Bedrock Agents in the last 12 months (see below), a US region, and the CDK CLI:

```bash
npm install -g aws-cdk
cdk bootstrap
cdk deploy --context account=<your account id> --context region=us-east-1
```

The stack outputs the agent ID and the `LIVE` alias ID. You can try it from the Bedrock console's agent test window. The `gold` database has to exist already; [aws-data-lakehouse](https://github.com/RkSinghDeo/aws-data-lakehouse) builds one.

## Bedrock Agents is closed to new accounts

AWS renamed Bedrock Agents to Bedrock Agents Classic and stopped opening it to new customers on 30 July 2026. Agents that exist keep working, and accounts with Bedrock Agents activity in the past 12 months can still create them. Any other account gets an `AccessDeniedException` on `CreateAgent`, which means this stack cannot deploy there. There is no exception process. The AWS page is [Amazon Bedrock Agents Classic maintenance mode](https://docs.aws.amazon.com/bedrock/latest/userguide/agents-classic-maintenance-mode.html).

The replacement AWS points to is the managed agent harness in Bedrock AgentCore, where action groups become MCP tools behind an AgentCore gateway. My plan for moving this repo:

1. Split the Lambda into the three tools as plain functions and a thin adapter for the Bedrock Agents event shape. The guard and its tests stay as they are; only the envelope changes.
2. Add a second adapter for the AgentCore gateway, so the same Lambda can serve both while I compare them.
3. Replace `CfnAgent` and `CfnAgentAlias` with the AgentCore harness, gateway and an IAM role scoped to the gateway, and move the agent instruction into the harness system prompt.
4. Keep the old stack in a branch until the new one answers the same test questions.

None of that is done yet. Today the repo still deploys the Classic agent.

## What it costs

| Resource | Per query |
|----------|-----------|
| Bedrock Claude Sonnet 4.6 | ~$0.003 input + ~$0.015 output |
| Lambda (athena_executor) | ~$0.00001 |
| Athena query | ~$0.005 per 5 GB scanned (Iceberg partition pruning keeps it low) |
| **Total per query** | **~$0.02–0.05** |

These are estimates from the first version of the README, not measured. The agent has no idle cost; you pay per conversation turn, plus a little S3 for query results that expire after a day.

## What I would do differently

- **Make permissions the real boundary, not the regex.** The guard is a deny list on text, and the Lambda role can read every Glue table and S3 object in the account (`resources=["*"]`). If the regex misses something, nothing else stops it. Lake Formation grants on just the gold tables would mean a missed case fails at Athena instead of returning data.
- **Parse the SQL instead of matching it.** A parser such as sqlglot would let me check the statement type and the tables it reads from the tree, rather than guessing from keywords.
- **Keep the restricted list out of the code.** It is three hard coded names. It should come from table tags or a config the data owners control.
- **Check the query state on every path.** `run_sql_query` raises if Athena did not succeed, but `list_tables` and `describe_table` ignore the state and go straight to fetching results, so a failed query shows up as a confusing error.
- **Stop sleeping inside the Lambda.** It polls Athena every 2 seconds for up to 2 minutes and pays for that wait. That is fine at this volume, but a Step Functions wait or Athena's result reuse would be cheaper at more queries.
- **Return typed values.** Every cell comes back as a string, so the model does arithmetic on text. Passing the column types from the result metadata would help it.
- **Set log retention and stop logging raw parameters.** The handler prints the full SQL and parameters, and the log group keeps them forever by default.
- **Start on AgentCore.** If I were starting today, I would build on the AgentCore harness from day one rather than an agent service that is now in maintenance mode.

## Layout

```
app.py                                CDK app
infrastructure/stacks/agent_stack.py  bucket, workgroup, Lambda, agent, alias
lambdas/athena_executor/handler.py    the three tools and the SQL guard
tests/unit/                           guard, restricted tables, envelopes, model access
```
