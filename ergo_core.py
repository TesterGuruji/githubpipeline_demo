import io
import json
import xml.etree.ElementTree as ET

import boto3
import numpy as np
import pandas as pd

AWS_REGION = "us-east-1"
MODEL_ID = "us.amazon.ergo-1.0"

# ==========================================
# AWS BEDROCK CONNECTION
# ==========================================

def get_bedrock_client():
    return boto3.client(
        "bedrock-runtime",
        region_name=AWS_REGION
    )

def parse_jmeter_file(file_bytes):

    # Detect XML JTL
    if file_bytes.lstrip().startswith(b"<"):

        records = []

        for _, element in ET.iterparse(
            io.BytesIO(file_bytes),
            events=("end",)
        ):
            if element.tag.endswith("Sample") or \
               element.tag.endswith("sample"):

                records.append(dict(element.attrib))
                element.clear()

        if not records:
            raise ValueError("No JMeter samples found in XML file.")

        df = pd.DataFrame(records)

    else:
        df = pd.read_csv(
            io.BytesIO(file_bytes),
            sep=None,
            engine="python",
            on_bad_lines="skip"
        )

    # Normalize column names
    df.columns = [
        str(col).strip().lower()
        for col in df.columns
    ]

    # Handle JMeter XML attribute names
    aliases = {
        "t": "elapsed",
        "ts": "timestamp",
        "lb": "label",
        "s": "success",
        "rc": "responsecode",
        "lt": "latency",
        "ct": "connect",
        "na": "allthreads",
        "ng": "grpthreads"
    }

    for old, new in aliases.items():
        if old in df.columns and new not in df.columns:
            df.rename(columns={old: new}, inplace=True)

    # Required fields
    if "elapsed" not in df.columns:
        raise ValueError("Missing elapsed/response time column.")

    if "label" not in df.columns:
        df["label"] = "Unknown Transaction"

    df["elapsed"] = pd.to_numeric(
        df["elapsed"], errors="coerce"
    )

    df = df.dropna(subset=["elapsed"])
    df = df[df["elapsed"] >= 0].copy()

    if df.empty:
        raise ValueError("No valid JMeter samples found.")

    # Convert success field to boolean
    if "success" in df.columns:
        df["success"] = (
            df["success"]
            .astype(str)
            .str.strip()
            .str.lower()
            .isin(["true", "1", "yes"])
        )
    else:
        df["success"] = True

    # Parse timestamps
    if "timestamp" in df.columns:

        raw_ts = df["timestamp"]

        numeric_ts = pd.to_numeric(
            raw_ts, errors="coerce"
        )

        if numeric_ts.notna().all():
            df["timestamp"] = pd.to_datetime(
                numeric_ts,
                unit="ms",
                errors="coerce",
                utc=True
            )
        else:
            df["timestamp"] = pd.to_datetime(
                raw_ts,
                errors="coerce",
                utc=True
            )

    else:
        df["timestamp"] = pd.NaT

    df["label"] = (
        df["label"].fillna("Unknown").astype(str)
    )

    return df


# ==========================================
# PERFORMANCE METRICS
# ==========================================

def calculate_metrics(df):

    total = len(df)
    failed = int((~df["success"]).sum())

    response = df["elapsed"]

    timestamps = df["timestamp"].dropna()

    if len(timestamps) >= 2:
        duration = max(
            1,
            (
                timestamps.max() - timestamps.min()
            ).total_seconds()
        )
    else:
        duration = None

    throughput = (
        round(total / duration, 2)
        if duration else None
    )

    metrics = {
        "total_samples": total,
        "successful_samples": total - failed,
        "failed_samples": failed,
        "error_rate_percent": round(
            failed / total * 100, 2
        ),
        "avg_response_ms": round(
            response.mean(), 2
        ),
        "median_response_ms": round(
            response.median(), 2
        ),
        "p90_response_ms": round(
            response.quantile(0.90), 2
        ),
        "p95_response_ms": round(
            response.quantile(0.95), 2
        ),
        "p99_response_ms": round(
            response.quantile(0.99), 2
        ),
        "min_response_ms": float(
            response.min()
        ),
        "max_response_ms": float(
            response.max()
        ),
        "throughput_rps": throughput,
        "test_duration_seconds": round(
            duration, 2
        ) if duration else None
    }

    return metrics


# ==========================================
# TRANSACTION-WISE ANALYSIS
# ==========================================

def transaction_analysis(df):

    result = (
        df.groupby("label")
        .agg(
            samples=("elapsed", "count"),
            avg_response=("elapsed", "mean"),
            p95_response=(
                "elapsed",
                lambda x: x.quantile(0.95)
            ),
            max_response=("elapsed", "max"),
            errors=("success", lambda x: (~x).sum())
        )
        .reset_index()
    )

    result["error_rate"] = (
        result["errors"] / result["samples"] * 100
    )

    return result.round(2)


# ==========================================
# TIME-SERIES ANALYSIS
# ==========================================

def throughput_analysis(df):

    valid = df.dropna(subset=["timestamp"]).copy()

    if valid.empty:
        return None

    valid = valid.set_index("timestamp")

    # 10-second time buckets
    result = (
        valid.resample("10s")
        .agg(
            requests=("elapsed", "count"),
            avg_response=("elapsed", "mean"),
            errors=("success", lambda x: (~x).sum())
        )
        .reset_index()
    )

    result["throughput"] = (
        result["requests"] / 10
    )

    return result


# ==========================================
# AMAZON ERGO AI ANALYSIS
# ==========================================


def analyze_with_ergo(metrics, transactions, sla_p95, sla_error):

    client = get_bedrock_client()

    transaction_data = (
        transactions.head(30).to_dict(orient="records")
    )

    analysis_input = {
        "overall_metrics": metrics,
        "transaction_metrics": transaction_data,
        "sla_thresholds": {
            "maximum_p95_ms": sla_p95,
            "maximum_error_rate_percent": sla_error
        }
    }

    # Convert NumPy/Pandas values into JSON-compatible values
    def json_converter(obj):
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.bool_):
            return bool(obj)
        if isinstance(obj, pd.Timestamp):
            return obj.isoformat()
        raise TypeError(
            f"Cannot serialize {type(obj).__name__}"
        )

    analysis_json = json.dumps(
        analysis_input,
        indent=2,
        default=json_converter,
        allow_nan=False
    )

    
    system_prompt = """
    You are an expert Senior Performance Test Engineer.

    Analyze the supplied JMeter performance metrics.

    Generate a concise professional report with these sections:

    1. Executive Summary
    2. Overall Performance Health
    3. SLA Compliance
    4. Slowest Transactions
    5. Error Analysis
    6. Potential Bottlenecks
    7. Recommended Investigation Steps
    8. Optimization Recommendations

    Instructions:
    - Use supplied metrics as facts.
    - Identify SLA violations.
    - Highlight suspicious response-time patterns.
    - Distinguish bottleneck hypotheses from confirmed findings.
    - Do not invent CPU, memory or database metrics.
    - Keep the report concise and actionable.
    - Use Markdown formatting.
    """


    user_prompt = f"""
    Analyze these JMeter results:

    {analysis_json}
    """

    print("Calling Amazon Bedrock...")
    print("Model:", MODEL_ID)
    print("Region:", AWS_REGION)

    response = client.converse(
        modelId=MODEL_ID,
        system=[
            {"text": system_prompt}
        ],
        messages=[
            {
                "role": "user",
                "content": [
                    {"text": user_prompt}
                ]
            }
        ],
        inferenceConfig={
            "maxTokens": 16384
        }
    )

    # Debug Bedrock response
    print("Bedrock HTTP Status:",
          response["ResponseMetadata"]["HTTPStatusCode"])

    print("Bedrock Request ID:",
          response["ResponseMetadata"]["RequestId"])

    print("Bedrock Stop Reason:",
          response.get("stopReason"))

    print("Bedrock Usage:",
          response.get("usage"))

    # Extract generated text
   
    content_blocks = (
        response["output"]["message"]["content"]
    )

    # Inspect block types without exposing reasoning content
    print(
        "Response block types:",
        [list(block.keys()) for block in content_blocks]
    )

    text_parts = [
        block["text"]
        for block in content_blocks
        if "text" in block
    ]

    report = "\n".join(text_parts).strip()

    stop_reason = response.get("stopReason")

    print("Stop reason:", stop_reason)
    print("Generated report length:", len(report))

    if not report:
        if stop_reason == "max_tokens":
            raise ValueError(
                "Ergo exhausted its token limit before "
                "producing the final answer. Increase "
                "maxTokens to 32768 and retry."
            )

        raise ValueError(
            f"No text response received. Stop reason: {stop_reason}"
        )

    return report, response.get("usage", {})

