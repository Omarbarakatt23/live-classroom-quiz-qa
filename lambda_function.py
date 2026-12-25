"""Standalone AWS Lambda handler (Python 3.12/3.13, stdlib + built-in boto3 only).

Generates a multi-section CSV summary of a classroom quiz & Q&A session,
uploads it to S3 under `reports/<room_code>_<timestamp>.csv`, publishes the
download link to SNS, and returns the CloudFront download URL.

Required Lambda environment variables:
  - S3_BUCKET: target S3 bucket name
Optional Lambda environment variables:
  - CLOUDFRONT_DOMAIN: CloudFront distribution domain (e.g. d1234.cloudfront.net)
  - SNS_TOPIC_ARN: SNS topic ARN for host email notifications
  - AWS_REGION: AWS region (defaults to us-east-1)
"""

import csv
import io
import json
import os
import re
from datetime import datetime, timezone

import boto3


def normalize_domain(domain: str) -> str:
    """Strip whitespace, leading http(s):// scheme, and trailing slashes from a domain."""
    cleaned = (domain or "").strip()
    cleaned = re.sub(r"^https?://", "", cleaned, flags=re.IGNORECASE)
    return cleaned.rstrip("/")


def build_session_csv(payload: dict) -> str:
    """Build a structured, UTF-8 CSV report from a serialized session payload."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)

    room_code = payload.get("room_code", "UNKNOWN")
    room_title = payload.get("room_title", "Classroom Session")
    exported_at = payload.get(
        "exported_at", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    leaderboard = payload.get("leaderboard", [])
    questions = payload.get("questions", [])
    qa_questions = payload.get("qa_questions", [])
    total_participants = payload.get("participant_count", len(leaderboard))
    total_votes = sum(int(q.get("total_votes", 0)) for q in questions)

    # Section 1: Session Summary
    writer.writerow(["SESSION SUMMARY"])
    writer.writerow(["Field", "Value"])
    writer.writerow(["Room Code", room_code])
    writer.writerow(["Room Title", room_title])
    writer.writerow(["Exported At", exported_at])
    writer.writerow(["Total Participants", total_participants])
    writer.writerow(["Total Questions", len(questions)])
    writer.writerow(["Total Votes", total_votes])
    writer.writerow(["Total Q&A Questions", len(qa_questions)])
    writer.writerow([])

    # Section 2: Leaderboard
    writer.writerow(["LEADERBOARD"])
    writer.writerow(
        ["Rank", "Display Name", "Score", "Correct Answers", "Total Votes", "Avg Response (ms)"]
    )
    for row in leaderboard:
        writer.writerow(
            [
                row.get("rank", ""),
                row.get("display_name", ""),
                row.get("score", 0),
                row.get("correct_answers", 0),
                row.get("total_votes", 0),
                row.get("avg_response_ms", 0),
            ]
        )
    writer.writerow([])

    # Section 3: Quiz / Poll Questions & Vote Breakdown
    writer.writerow(["QUIZ / POLL QUESTIONS"])
    writer.writerow(
        [
            "Question ID",
            "Prompt",
            "Correct Option",
            "Option A",
            "Votes A",
            "Option B",
            "Votes B",
            "Option C",
            "Votes C",
            "Option D",
            "Votes D",
            "Total Votes",
        ]
    )
    for q in questions:
        options = q.get("options") or {}
        counts = q.get("counts") or {}
        writer.writerow(
            [
                q.get("id", ""),
                q.get("prompt", ""),
                q.get("correct_option") or "Poll (Ungraded)",
                options.get("A", ""),
                counts.get("A", 0),
                options.get("B", ""),
                counts.get("B", 0),
                options.get("C", ""),
                counts.get("C", 0),
                options.get("D", ""),
                counts.get("D", 0),
                q.get("total_votes", 0),
            ]
        )
    writer.writerow([])

    # Section 4: Audience Q&A
    writer.writerow(["AUDIENCE Q&A"])
    writer.writerow(
        ["Q&A ID", "Author", "Anonymous", "Question", "Upvotes", "Pinned", "Answered", "Created At"]
    )
    for item in qa_questions:
        writer.writerow(
            [
                item.get("id", ""),
                item.get("author_name", ""),
                "Yes" if item.get("is_anonymous") else "No",
                item.get("content", ""),
                item.get("upvotes_count", 0),
                "Yes" if item.get("is_pinned") else "No",
                "Yes" if item.get("is_answered") else "No",
                item.get("created_at", ""),
            ]
        )

    return buffer.getvalue()


def _parse_event(event) -> dict:
    if isinstance(event, str):
        return json.loads(event)
    if isinstance(event, dict) and isinstance(event.get("body"), str):
        return json.loads(event["body"])
    if isinstance(event, dict):
        return event
    raise ValueError("Unsupported Lambda event payload format.")


def lambda_handler(event, context):
    """AWS Lambda entry point: builds CSV, uploads to S3, notifies via SNS, returns link."""
    payload = _parse_event(event)

    region = os.environ.get("AWS_REGION", "us-east-1").strip() or "us-east-1"
    s3_bucket = os.environ.get("S3_BUCKET", "").strip()
    cloudfront_domain = normalize_domain(os.environ.get("CLOUDFRONT_DOMAIN", ""))
    sns_topic_arn = os.environ.get("SNS_TOPIC_ARN", "").strip()

    if not s3_bucket:
        raise ValueError("Missing required environment variable: S3_BUCKET")

    raw_code = str(payload.get("room_code", "SESSION")).upper()
    safe_code = re.sub(r"[^A-Za-z0-9_-]", "", raw_code) or "SESSION"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"{safe_code}_{timestamp}.csv"
    s3_key = f"reports/{filename}"

    csv_content = build_session_csv(payload)

    # Inherits IAM credentials automatically from Lambda execution role (LabRole).
    s3_client = boto3.client("s3", region_name=region)
    s3_client.put_object(
        Bucket=s3_bucket,
        Key=s3_key,
        Body=csv_content.encode("utf-8"),
        ContentType="text/csv; charset=utf-8",
        ContentDisposition=f'attachment; filename="{filename}"',
    )

    if cloudfront_domain:
        download_url = f"https://{cloudfront_domain}/{s3_key}"
    else:
        download_url = f"https://{s3_bucket}.s3.{region}.amazonaws.com/{s3_key}"

    sns_notified = False
    if sns_topic_arn:
        room_title = payload.get("room_title", "Classroom Session")
        participants = payload.get("participant_count", len(payload.get("leaderboard", [])))
        questions_count = len(payload.get("questions", []))
        qa_count = len(payload.get("qa_questions", []))

        message = (
            f"Your Live Classroom session report is ready.\n\n"
            f"Room Code: {safe_code}\n"
            f"Session Title: {room_title}\n"
            f"Participants: {participants}\n"
            f"Questions: {questions_count}\n"
            f"Audience Q&A Entries: {qa_count}\n\n"
            f"Download CSV Report:\n{download_url}\n"
        )
        sns_client = boto3.client("sns", region_name=region)
        sns_client.publish(
            TopicArn=sns_topic_arn,
            Subject=f"Classroom Report Ready: {safe_code}"[:100],
            Message=message,
        )
        sns_notified = True

    return {
        "statusCode": 200,
        "download_url": download_url,
        "s3_key": s3_key,
        "filename": filename,
        "sns_notified": sns_notified,
    }
