#!/usr/bin/env python3
import aws_cdk as cdk

from infrastructure.stacks.agent_stack import BedrockDataAgentStack

app = cdk.App()

env = cdk.Environment(
    account=app.node.try_get_context("account"),
    region=app.node.try_get_context("region") or "us-east-1",
)

BedrockDataAgentStack(app, "BedrockDataAgentStack", env=env)
app.synth()
