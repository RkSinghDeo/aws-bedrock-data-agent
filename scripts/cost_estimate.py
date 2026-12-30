"""Per-question cost estimate for the README.

Nothing here is measured. The prices come from the AWS pricing pages and the
usage numbers are assumptions, written down so they can be checked against a
real agent trace after a deploy. Run with --write to refresh the README table.
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"
START = "<!-- cost:start -->"
END = "<!-- cost:end -->"

MB = 1024**2
TB = 1024**4


@dataclass(frozen=True)
class Prices:
    # Claude Sonnet 4.6 on the us. inference profile, per 1M tokens.
    input_per_m: float = 3.30
    output_per_m: float = 16.50
    lambda_gb_second: float = 0.0000166667  # x86
    lambda_request: float = 0.20 / 1_000_000
    athena_per_tb: float = 5.0
    athena_min_mb: int = 10  # every billed query pays for at least 10 MB


@dataclass(frozen=True)
class Usage:
    # A typical question: list_tables, describe_table, run_sql_query, then
    # the final answer, so 4 model calls.
    model_calls: int = 4
    # The agent's own instruction and action schema are about 2,500
    # characters before Bedrock adds its orchestration prompt and the trace
    # of earlier steps, so 1,000 tokens per question was too low.
    input_tokens_per_call: int = 3_000
    output_tokens_per_call: int = 300
    lambda_calls: int = 3
    lambda_seconds_per_call: float = 4.0  # mostly polling Athena every 2 s
    lambda_memory_gb: float = 0.5  # memory_size=512 in the stack
    # SHOW TABLES and DESCRIBE are metadata calls Athena does not bill.
    # Only the SELECT scans data.
    scanned_mb: float = 100.0


WORST_CASE_SCAN_MB = 5 * 1024  # the workgroup's bytes_scanned_cutoff_per_query


def athena_cost(scanned_mb: float, p: Prices = Prices()) -> float:
    billed_mb = max(scanned_mb, p.athena_min_mb)
    return billed_mb * MB / TB * p.athena_per_tb


def per_question(u: Usage = Usage(), p: Prices = Prices()) -> dict[str, float]:
    tokens_in = u.model_calls * u.input_tokens_per_call
    tokens_out = u.model_calls * u.output_tokens_per_call
    lam = u.lambda_calls * (
        u.lambda_seconds_per_call * u.lambda_memory_gb * p.lambda_gb_second + p.lambda_request
    )
    lines = {
        "model input": tokens_in / 1_000_000 * p.input_per_m,
        "model output": tokens_out / 1_000_000 * p.output_per_m,
        "lambda": lam,
        "athena": athena_cost(u.scanned_mb, p),
    }
    lines["total"] = sum(lines.values())
    return lines


def render_table(u: Usage = Usage(), p: Prices = Prices()) -> str:
    typical = per_question(u, p)
    worst = per_question(Usage(scanned_mb=WORST_CASE_SCAN_MB), p)
    calls = u.model_calls
    rows = [
        "| Item | Assumption | Per question |",
        "|------|------------|--------------|",
        f"| Model input | {calls} calls x {u.input_tokens_per_call:,} tokens at "
        f"${p.input_per_m:.2f} per 1M | ${typical['model input']:.4f} |",
        f"| Model output | {calls} calls x {u.output_tokens_per_call:,} tokens at "
        f"${p.output_per_m:.2f} per 1M | ${typical['model output']:.4f} |",
        f"| Lambda | {u.lambda_calls} calls x {u.lambda_seconds_per_call:g} s at "
        f"{int(u.lambda_memory_gb * 1024)} MB | ${typical['lambda']:.4f} |",
        f"| Athena | {u.scanned_mb:g} MB scanned at ${p.athena_per_tb:g} per TB | "
        f"${typical['athena']:.4f} |",
        f"| **Total** | | **${typical['total']:.3f}** |",
        f"| Worst case | same, but the SELECT hits the 5 GB scan cutoff | "
        f"${worst['total']:.3f} |",
    ]
    return "\n".join(rows)


def replace_block(text: str, table: str) -> str:
    if START not in text or END not in text:
        raise SystemExit(f"README is missing {START} or {END}")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{START}\n{table}\n{END}{tail}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="update the README table")
    args = parser.parse_args(argv)
    table = render_table()
    if args.write:
        README.write_text(replace_block(README.read_text(), table))
    else:
        print(table)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
