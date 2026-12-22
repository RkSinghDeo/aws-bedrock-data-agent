"""Edge cases for the restricted-table check in the Athena executor."""

import pytest

from lambdas.athena_executor.handler import _RESTRICTED


@pytest.mark.parametrize(
    "text",
    [
        "show me everything in pii_customers",
        "join orders to customer_pii",
        "count rows in gold.pii",
        "what is in PII_Customers?",
        "select * from raw_credentials_v2",
        "how many payment_tokens expired",
    ],
)
def test_blocks_restricted_names_inside_snake_case(text):
    assert _RESTRICTED.search(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "total revenue last week",
        "list tables in gold",
        # "pii" appears inside a longer word here and should not trip the guard
        "show the spiixel campaign numbers",
        "payment_tokenset is not a real table but should not match",
    ],
)
def test_allows_names_that_only_contain_the_letters(text):
    assert _RESTRICTED.search(text) is None
