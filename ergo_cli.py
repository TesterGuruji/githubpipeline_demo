
import argparse
import json
from pathlib import Path

from ergo_core import (
    parse_jmeter_file,
    calculate_metrics,
    transaction_analysis,
    analyze_with_ergo
)


def main():

    parser = argparse.ArgumentParser(
        description="ErgoPerf AI - Automated JMeter Analyzer"
    )

    parser.add_argument(
        "--input",
        required=True,
        help="Path to JMeter JTL/CSV/XML file"
    )

    parser.add_argument(
        "--output",
        default="results/ergo-performance-report.md",
        help="Output Markdown report path"
    )

    parser.add_argument(
        "--sla-p95",
        type=float,
        default=1000,
        help="Maximum P95 response time in milliseconds"
    )

    parser.add_argument(
        "--sla-error",
        type=float,
        default=1.0,
        help="Maximum error rate percentage"
    )

    args = parser.parse_args()

    input_file = Path(args.input)
    output_file = Path(args.output)

    if not input_file.exists():
        raise FileNotFoundError(
            f"JMeter results not found: {input_file}"
        )

    print("=" * 60)
    print("ERGO PERF AI - AUTOMATED ANALYSIS")
    print("=" * 60)

    # 1. Read JMeter results
    print("\n[1/5] Reading JMeter results...")

    df = parse_jmeter_file(input_file.read_bytes())

    print(f"Total samples loaded: {len(df)}")

    # 2. Calculate performance metrics
    print("\n[2/5] Calculating performance metrics...")

    metrics = calculate_metrics(df)

    print(
    json.dumps(
        metrics,
        indent=2,
        default=lambda obj: (
            obj.item() if hasattr(obj, "item") else str(obj)
        )
    )
)

    # 3. Transaction-wise analysis
    print("\n[3/5] Performing transaction analysis...")

    transactions = transaction_analysis(df)

    print(transactions.head(10).to_string(index=False))

    # 4. Invoke Amazon Ergo
    print("\n[4/5] Sending results to Amazon Bedrock...")

    report, usage = analyze_with_ergo(
        metrics,
        transactions,
        args.sla_p95,
        args.sla_error
    )

    # 5. Save AI report
    print("\n[5/5] Saving AI performance report...")

    output_file.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    output_file.write_text(
        report,
        encoding="utf-8"
    )

    print("\n" + "=" * 60)
    print("AI ANALYSIS COMPLETED SUCCESSFULLY")
    print("=" * 60)

    print(f"Report location: {output_file}")
    print(f"Input tokens: {usage.get('inputTokens', 'N/A')}")
    print(f"Output tokens: {usage.get('outputTokens', 'N/A')}")


if __name__ == "__main__":
    main()