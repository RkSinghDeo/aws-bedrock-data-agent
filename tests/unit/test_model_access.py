"""The agent's role has to cover the model it is set to use."""

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infrastructure.stacks.agent_stack import INFERENCE_PROFILE, MODEL_ID, BedrockDataAgentStack


def test_role_can_call_the_agents_model():
    env = cdk.Environment(account="111111111111", region="us-east-1")
    template = Template.from_stack(BedrockDataAgentStack(cdk.App(), "TestStack", env=env))

    template.has_resource_properties("AWS::Bedrock::Agent", {"FoundationModel": INFERENCE_PROFILE})
    policies = str(template.find_resources("AWS::IAM::Policy"))
    assert f"inference-profile/{INFERENCE_PROFILE}" in policies
    assert f"foundation-model/{MODEL_ID}" in policies
