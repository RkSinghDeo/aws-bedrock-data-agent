import os
import sys
from pathlib import Path

# The executor reads RESULTS_BUCKET at import time, which is right for Lambda
# (fail at cold start, not on the first query) but means the tests need it set
# before anything imports the handler.
os.environ.setdefault("RESULTS_BUCKET", "test-results-bucket")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

# Let "from lambdas..." work when pytest is run from any directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
