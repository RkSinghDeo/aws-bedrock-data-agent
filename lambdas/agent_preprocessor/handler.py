"""
Agent Pre-processor — optional Lambda for Bedrock Agent pre-processing hook.

Sanitizes user input, adds session context (e.g., user department, allowed
databases), and blocks queries that reference restricted tables.
"""

import re

# \b treats "_" as a word character, so r"\bpii\b" never matched "pii_customers"
# or "customer_pii". These lookarounds only treat letters and digits as part of
# the word, so snake_case table names like pii_customers are caught.
_WORD_START = r"(?<![a-z0-9])"
_WORD_END = r"(?![a-z0-9])"

BLOCKED_TABLE_PATTERNS = [
    _WORD_START + r"pii" + _WORD_END,
    _WORD_START + r"raw_credentials" + _WORD_END,
    _WORD_START + r"payment_tokens" + _WORD_END,
]


def _contains_blocked_pattern(text: str) -> str | None:
    lower = text.lower()
    for pattern in BLOCKED_TABLE_PATTERNS:
        if re.search(pattern, lower):
            return pattern
    return None


def handler(event: dict, context: object) -> dict:
    """
    Bedrock Agent pre-processing Lambda.
    Validates user input and optionally enriches session attributes.
    """
    input_text = event.get("inputText", "")
    session_attributes = event.get("sessionAttributes", {})
    prompt_attributes = event.get("promptSessionAttributes", {})

    blocked = _contains_blocked_pattern(input_text)
    if blocked:
        return {
            "messageVersion": "1.0",
            "response": {
                "actionGroupInvocationOutput": {
                    "text": (
                        "I'm unable to run queries against restricted tables. "
                        "Please contact your data governance team for access."
                    )
                },
                "promptMetadata": {"promptType": "PRE_PROCESSING"},
                "overrideType": "RETURNCONTROL",
                "repromptResponse": {
                    "source": "PARSER",
                    "text": "Query blocked by data governance policy.",
                },
            },
        }

    # Inject session context the agent can use in its prompt
    prompt_attributes["allowed_database"] = session_attributes.get("database", "gold")
    prompt_attributes["max_rows"] = "50"

    return {
        "messageVersion": "1.0",
        "response": {
            "inputText": input_text,
            "promptMetadata": {"promptType": "PRE_PROCESSING"},
            "sessionAttributes": session_attributes,
            "promptSessionAttributes": prompt_attributes,
        },
    }
