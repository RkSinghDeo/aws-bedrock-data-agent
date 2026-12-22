from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
)
from aws_cdk import aws_athena as athena
from aws_cdk import aws_bedrock as bedrock
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_s3 as s3
from constructs import Construct


class BedrockDataAgentStack(Stack):
    """
    Amazon Bedrock Data Agent stack.

    Deploys a Bedrock Agent with an Athena action group so users can ask
    natural-language questions against the Gold layer of the data lakehouse.

    Components:
    - S3 bucket for Athena query results
    - Athena workgroup scoped to the Gold Iceberg database
    - Lambda: athena_executor — action group handler (run_sql_query, list_tables, describe_table)
    - Lambda: agent_preprocessor — pre-processing hook (input validation, session enrichment)
    - Bedrock Agent (Claude 3.5 Sonnet) with the Athena action group
    - Bedrock Agent Alias (LIVE)
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs: object) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # ── S3: Athena query results ──────────────────────────────────────────
        results_bucket = s3.Bucket(
            self,
            "AgentResultsBucket",
            bucket_name=f"bedrock-agent-athena-results-{self.account}-{self.region}",
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            lifecycle_rules=[
                s3.LifecycleRule(id="expire-results", expiration=Duration.days(1))
            ],
        )

        # ── Athena workgroup ──────────────────────────────────────────────────
        workgroup = athena.CfnWorkGroup(
            self,
            "AgentWorkgroup",
            name="bedrock-agent-queries",
            work_group_configuration=athena.CfnWorkGroup.WorkGroupConfigurationProperty(
                result_configuration=athena.CfnWorkGroup.ResultConfigurationProperty(
                    output_location=f"s3://{results_bucket.bucket_name}/results/"
                ),
                enforce_work_group_configuration=True,
                bytes_scanned_cutoff_per_query=5 * 1024**3,  # 5 GB safety limit
            ),
        )

        # ── Lambda execution role ─────────────────────────────────────────────
        lambda_role = iam.Role(
            self,
            "AgentLambdaRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "service-role/AWSLambdaBasicExecutionRole"
                )
            ],
        )
        results_bucket.grant_read_write(lambda_role)
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:StopQueryExecution",
                    "glue:GetDatabase",
                    "glue:GetTable",
                    "glue:GetTables",
                    "glue:GetPartitions",
                    # Read Gold Iceberg tables on S3 — narrow to lakehouse bucket in prod
                    "s3:GetObject",
                    "s3:ListBucket",
                ],
                resources=["*"],
            )
        )

        # ── Athena Executor Lambda ────────────────────────────────────────────
        athena_fn = lambda_.Function(
            self,
            "AthenaExecutorFn",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="handler.handler",
            code=lambda_.Code.from_asset("lambdas/athena_executor"),
            role=lambda_role,
            timeout=Duration.minutes(3),
            memory_size=512,
            environment={
                "RESULTS_BUCKET": results_bucket.bucket_name,
                "ATHENA_WORKGROUP": workgroup.name,
                "ATHENA_DATABASE": "gold",
            },
            description="Bedrock Agent action group — executes Athena SQL and returns results",
        )

        # ── Agent Pre-processor Lambda ────────────────────────────────────────
        preprocessor_fn = lambda_.Function(
            self,
            "AgentPreprocessorFn",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="handler.handler",
            code=lambda_.Code.from_asset("lambdas/agent_preprocessor"),
            role=lambda_role,
            timeout=Duration.seconds(10),
            memory_size=256,
            description="Bedrock Agent pre-processing hook — validates and enriches user input",
        )

        # ── Bedrock Agent service role ─────────────────────────────────────────
        agent_role = iam.Role(
            self,
            "BedrockAgentRole",
            role_name=f"AmazonBedrockExecutionRoleForAgents_{construct_id}",
            assumed_by=iam.ServicePrincipal(
                "bedrock.amazonaws.com",
                conditions={
                    "StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {
                        "aws:SourceArn": f"arn:aws:bedrock:{self.region}:{self.account}:agent/*"
                    },
                },
            ),
        )
        agent_role.add_to_policy(
            iam.PolicyStatement(
                actions=["bedrock:InvokeModel"],
                resources=[
                    f"arn:aws:bedrock:{self.region}::foundation-model/anthropic.claude-3-5-sonnet-20241022-v2:0"
                ],
            )
        )
        # Allow agent to invoke the action group Lambda
        agent_role.add_to_policy(
            iam.PolicyStatement(
                actions=["lambda:InvokeFunction"],
                resources=[athena_fn.function_arn, preprocessor_fn.function_arn],
            )
        )

        # Allow Bedrock to invoke the Lambdas
        athena_fn.add_permission(
            "AllowBedrock",
            principal=iam.ServicePrincipal("bedrock.amazonaws.com"),
            action="lambda:InvokeFunction",
            source_account=self.account,
        )
        preprocessor_fn.add_permission(
            "AllowBedrock",
            principal=iam.ServicePrincipal("bedrock.amazonaws.com"),
            action="lambda:InvokeFunction",
            source_account=self.account,
        )

        # ── Bedrock Agent ─────────────────────────────────────────────────────
        agent = bedrock.CfnAgent(
            self,
            "DataLakehouseAgent",
            agent_name="DataLakehouseAgent",
            description=(
                "Natural language interface to the AWS data lakehouse. "
                "Ask questions in plain English — the agent generates and executes Athena SQL."
            ),
            foundation_model="anthropic.claude-3-5-sonnet-20241022-v2:0",
            agent_resource_role_arn=agent_role.role_arn,
            instruction=(
                "You are a helpful data analyst assistant with access to an AWS data lakehouse "
                "built on Apache Iceberg and Amazon Athena. The Gold layer database is named 'gold' "
                "and contains aggregated business metrics tables.\n\n"
                "When a user asks a data question:\n"
                "1. Use list_tables to discover available tables if needed.\n"
                "2. Use describe_table to understand the schema.\n"
                "3. Write a correct SELECT query and run it with run_sql_query.\n"
                "4. Present the results clearly with context. Include totals and trends.\n\n"
                "Always limit queries to 50 rows unless the user explicitly requests more. "
                "Never write DML statements (INSERT, UPDATE, DELETE, DROP). "
                "If a query returns no results, say so and suggest alternative approaches."
            ),
            idle_session_ttl_in_seconds=1800,
            auto_prepare=True,
            action_groups=[
                bedrock.CfnAgent.AgentActionGroupProperty(
                    action_group_name="AthenaQueryActionGroup",
                    description="Execute SQL queries and explore tables in the Gold Iceberg lakehouse",
                    action_group_executor=bedrock.CfnAgent.ActionGroupExecutorProperty(
                        lambda_=athena_fn.function_arn,
                    ),
                    api_schema=bedrock.CfnAgent.APISchemaProperty(
                        payload=self._openapi_schema(),
                    ),
                )
            ],
        )

        # ── Agent Alias (LIVE) ────────────────────────────────────────────────
        alias = bedrock.CfnAgentAlias(
            self,
            "AgentLiveAlias",
            agent_id=agent.attr_agent_id,
            agent_alias_name="LIVE",
            description="Production alias — points to the latest prepared agent version",
        )

        # ── Outputs ───────────────────────────────────────────────────────────
        CfnOutput(self, "AgentId", value=agent.attr_agent_id, description="Bedrock Agent ID")
        CfnOutput(self, "AgentAliasId", value=alias.attr_agent_alias_id, description="LIVE alias ID")
        CfnOutput(self, "AthenaExecutorArn", value=athena_fn.function_arn)
        CfnOutput(self, "ResultsBucket", value=results_bucket.bucket_name)

    @staticmethod
    def _openapi_schema() -> str:
        schema = {
            "openapi": "3.0.0",
            "info": {"title": "Athena Query API", "version": "1.0.0"},
            "paths": {
                "/run_sql_query": {
                    "post": {
                        "summary": "Execute a SELECT SQL query on the Athena/Iceberg Gold layer",
                        "operationId": "run_sql_query",
                        "requestBody": {
                            "required": True,
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["sql"],
                                        "properties": {
                                            "sql": {
                                                "type": "string",
                                                "description": "A valid SELECT SQL query targeting the gold database",
                                            }
                                        },
                                    }
                                }
                            },
                        },
                        "responses": {
                            "200": {
                                "description": "Query results",
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "query": {"type": "string"},
                                                "row_count": {"type": "integer"},
                                                "results": {
                                                    "type": "array",
                                                    "items": {"type": "object"},
                                                },
                                            },
                                        }
                                    }
                                },
                            }
                        },
                    }
                },
                "/list_tables": {
                    "get": {
                        "summary": "List all tables in the Gold Iceberg database",
                        "operationId": "list_tables",
                        "responses": {
                            "200": {
                                "description": "Table list",
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "database": {"type": "string"},
                                                "tables": {
                                                    "type": "array",
                                                    "items": {"type": "string"},
                                                },
                                            },
                                        }
                                    }
                                },
                            }
                        },
                    }
                },
                "/describe_table": {
                    "get": {
                        "summary": "Describe the columns and types of a table",
                        "operationId": "describe_table",
                        "parameters": [
                            {
                                "name": "table_name",
                                "in": "query",
                                "required": True,
                                "schema": {"type": "string"},
                                "description": "Name of the table to describe",
                            }
                        ],
                        "responses": {
                            "200": {
                                "description": "Table schema",
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "table": {"type": "string"},
                                                "columns": {
                                                    "type": "array",
                                                    "items": {"type": "object"},
                                                },
                                            },
                                        }
                                    }
                                },
                            }
                        },
                    }
                },
            },
        }
        import json
        return json.dumps(schema)
