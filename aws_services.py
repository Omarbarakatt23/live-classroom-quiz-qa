"""AWS integration helpers: IMDSv2 metadata lookup and dual-mode CSV report export."""

import json
import os
import re
from datetime import datetime, timezone

import boto3
import requests

from lambda_function import build_session_csv, normalize_domain

IMDS_TOKEN_URL = "http://169.254.169.254/latest/api/token"
IMDS_META_BASE = "http://169.254.169.254/latest/meta-data"
IMDS_TIMEOUT_SECONDS = 0.5


def get_ec2_metadata() -> dict[str, str]:
    """Fetch EC2 instance ID and Availability Zone via IMDSv2 with a 0.5s timeout.

    Falls back to {"instance_id": "Local Machine", "availability_zone": "local"}
    outside EC2 or if IMDS is unreachable.
    """
    fallback = {"instance_id": "Local Machine", "availability_zone": "local"}
    try:
        token_resp = requests.put(
            IMDS_TOKEN_URL,
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "21600"},
            timeout=IMDS_TIMEOUT_SECONDS,
        )
        if token_resp.status_code != 200 or not token_resp.text.strip():
            return fallback

        headers = {"X-aws-ec2-metadata-token": token_resp.text.strip()}
        id_resp = requests.get(
            f"{IMDS_META_BASE}/instance-id",
            headers=headers,
            timeout=IMDS_TIMEOUT_SECONDS,
        )
        az_resp = requests.get(
            f"{IMDS_META_BASE}/placement/availability-zone",
            headers=headers,
            timeout=IMDS_TIMEOUT_SECONDS,
        )
        if id_resp.status_code == 200 and az_resp.status_code == 200:
            instance_id = id_resp.text.strip()
            az = az_resp.text.strip()
            if instance_id:
                return {"instance_id": instance_id, "availability_zone": az or "unknown"}
    except requests.RequestException:
        return fallback
    return fallback


def build_session_payload(
    room,
    participant_count: int,
    leaderboard: list[dict],
    questions_data: list[dict],
    qa_data: list[dict],
) -> dict:
    """Serialize classroom session state into the JSON payload expected by Lambda."""
    return {
        "room_code": room.code,
        "room_title": room.title,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "participant_count": participant_count,
        "leaderboard": leaderboard,
        "questions": questions_data,
        "qa_questions": qa_data,
    }


def _export_local(payload: dict, app_config: dict) -> dict:
    """Generate CSV locally under static/reports/ and print simulated SNS notification."""
    reports_dir = app_config["LOCAL_REPORTS_DIR"]
    os.makedirs(reports_dir, exist_ok=True)

    raw_code = str(payload.get("room_code", "SESSION")).upper()
    safe_code = re.sub(r"[^A-Za-z0-9_-]", "", raw_code) or "SESSION"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"{safe_code}_{timestamp}.csv"
    s3_key = f"reports/{filename}"
    filepath = os.path.join(reports_dir, filename)

    csv_content = build_session_csv(payload)
    with open(filepath, "w", encoding="utf-8", newline="") as handle:
        handle.write(csv_content)

    download_url = f"/static/reports/{filename}"

    print("=" * 68)
    print("[SIMULATED SNS NOTIFICATION] (USE_AWS=false)")
    print(f"Subject: Classroom Report Ready: {safe_code}")
    print(f"Room: {payload.get('room_title', 'Classroom Session')} ({safe_code})")
    print(
        f"Summary: {payload.get('participant_count', 0)} participants, "
        f"{len(payload.get('questions', []))} questions, "
        f"{len(payload.get('qa_questions', []))} Q&A entries"
    )
    print(f"Local Download URL: {download_url}")
    print(f"Saved File: {filepath}")
    print("=" * 68, flush=True)

    return {
        "mode": "local",
        "download_url": download_url,
        "filename": filename,
        "s3_key": s3_key,
        "sns_notified": True,
    }


def _export_aws(payload: dict, app_config: dict) -> dict:
    """Invoke the AWS Lambda report generator synchronously via boto3 (LabInstanceProfile)."""
    function_name = (app_config.get("LAMBDA_FUNCTION_NAME") or "").strip()
    region = (app_config.get("AWS_REGION") or "us-east-1").strip()
    cloudfront_domain = normalize_domain(app_config.get("CLOUDFRONT_DOMAIN") or "")

    if not function_name:
        raise RuntimeError(
            "LAMBDA_FUNCTION_NAME is not configured. Set it in .env when USE_AWS=true."
        )

    # Inherits IAM credentials automatically from EC2 LabInstanceProfile.
    lambda_client = boto3.client("lambda", region_name=region)
    response = lambda_client.invoke(
        FunctionName=function_name,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode("utf-8"),
    )

    raw_payload = response["Payload"].read().decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw_payload) if raw_payload else {}
    except json.JSONDecodeError:
        parsed = {"raw": raw_payload}

    function_error = response.get("FunctionError")
    if function_error:
        error_type = parsed.get("errorType", "") if isinstance(parsed, dict) else ""
        error_msg = parsed.get("errorMessage", raw_payload) if isinstance(parsed, dict) else raw_payload
        detail = f"{error_type}: {error_msg}".strip(": ") if error_type else error_msg
        raise RuntimeError(f"Lambda export failed ({function_error}): {detail}")

    status_code = int(parsed.get("statusCode", 200)) if isinstance(parsed, dict) else 200
    if status_code >= 400:
        err = parsed.get("error") or parsed.get("message") or raw_payload
        raise RuntimeError(f"Lambda returned HTTP {status_code}: {err}")

    s3_key = parsed.get("s3_key", "")
    download_url = parsed.get("download_url", "")
    if cloudfront_domain and s3_key:
        download_url = f"https://{cloudfront_domain}/{s3_key.lstrip('/')}"
    elif download_url and not download_url.startswith(("http://", "https://")):
        download_url = f"https://{normalize_domain(download_url)}"

    if not download_url:
        raise RuntimeError("Lambda succeeded but did not return a download_url or s3_key.")

    return {
        "mode": "aws",
        "download_url": download_url,
        "filename": parsed.get("filename") or os.path.basename(s3_key),
        "s3_key": s3_key,
        "sns_notified": bool(parsed.get("sns_notified", False)),
    }


def export_session_report(payload: dict, app_config: dict) -> dict:
    """Export session report locally or via AWS Lambda depending on USE_AWS."""
    if app_config.get("USE_AWS"):
        return _export_aws(payload, app_config)
    return _export_local(payload, app_config)
