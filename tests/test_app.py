"""Pytest test suite covering health, auth, rooms, voting, leaderboard, Q&A, CSV export, and Lambda."""

import io
import json
import os
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

from app import create_app
from aws_services import export_session_report
from lambda_function import lambda_handler, normalize_domain
from models import Question, Vote, db, utcnow


@pytest.fixture()
def app(tmp_path):
    db_file = tmp_path / "test.db"
    reports_dir = tmp_path / "reports"
    flask_app = create_app(
        {
            "TESTING": True,
            "USE_AWS": False,
            "SECRET_KEY": "test-secret-key",
            "HOST_PASSWORD": "test-host-password",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "LOCAL_REPORTS_DIR": str(reports_dir),
            "EC2_META": {"instance_id": "Local Machine", "availability_zone": "local"},
        }
    )
    with flask_app.app_context():
        db.drop_all()
        db.create_all()
    yield flask_app


@pytest.fixture()
def host_client(app):
    client = app.test_client()
    resp = client.post(
        "/host/login",
        data={"password": "test-host-password"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/host")
    return client


def _create_room(host_client, title="Test Cloud Session") -> str:
    resp = host_client.post("/host/rooms", data={"title": title}, follow_redirects=False)
    assert resp.status_code == 302
    location = resp.headers["Location"]
    code = location.rstrip("/").split("/")[-1]
    assert len(code) == 6
    assert code.isupper()
    return code


def _join_student(app, room_code: str, name: str):
    client = app.test_client()
    resp = client.post("/join", json={"room_code": room_code, "display_name": name})
    assert resp.status_code == 201
    return client, resp.get_json()


def test_health_endpoint_and_headers(app):
    client = app.test_client()
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "healthy"}
    assert resp.headers["X-Instance-Id"] == "Local Machine"
    assert resp.headers["X-Availability-Zone"] == "local"


def test_landing_badge_and_host_auth_protection(app):
    client = app.test_client()

    # Landing page renders Local Machine badge
    home = client.get("/")
    assert home.status_code == 200
    assert b"Local Machine" in home.data

    # Unauthenticated host page redirects to login
    assert client.get("/host").status_code == 302
    assert "/host/login" in client.get("/host").headers["Location"]

    # Unauthenticated host API returns 401
    assert client.post("/api/host/rooms/ABC123/questions/close").status_code == 401

    # Wrong password fails
    bad_login = client.post("/host/login", data={"password": "wrong"})
    assert bad_login.status_code == 200
    assert b"Invalid host password" in bad_login.data

    # Correct password succeeds
    ok_login = client.post("/host/login", data={"password": "test-host-password"})
    assert ok_login.status_code == 302
    assert client.get("/host").status_code == 200


def test_room_creation_question_lifecycle_and_unjoined_redirect(app, host_client):
    code = _create_room(host_client, "ALB & RDS Workshop")

    # Unjoined student redirected to join screen with prefilled code
    anon = app.test_client()
    redirect_resp = anon.get(f"/room/{code}", follow_redirects=False)
    assert redirect_resp.status_code == 302
    assert f"code={code}" in redirect_resp.headers["Location"]

    # Host adds and activates question
    q_resp = host_client.post(
        f"/api/host/rooms/{code}/questions",
        json={
            "prompt": "Which service handles HTTP load balancing?",
            "option_a": "ALB",
            "option_b": "S3",
            "option_c": "SNS",
            "correct_option": "A",
            "activate_now": True,
        },
    )
    assert q_resp.status_code == 201
    q_data = q_resp.get_json()
    assert q_data["is_active"] is True
    assert q_data["correct_option"] == "A"

    # Host room HTML loads cleanly
    assert host_client.get(f"/host/room/{code}").status_code == 200

    # Host closes voting
    close_resp = host_client.post(f"/api/host/rooms/{code}/questions/close")
    assert close_resp.status_code == 200
    state = host_client.get(f"/api/rooms/{code}/state").get_json()
    assert state["active_question"] is None

    # Re-activating brings it back
    act_resp = host_client.post(f"/api/host/rooms/{code}/questions/{q_data['id']}/activate")
    assert act_resp.status_code == 200
    assert act_resp.get_json()["is_active"] is True


def test_student_voting_rules_and_answer_hiding(app, host_client):
    code = _create_room(host_client)
    q1 = host_client.post(
        f"/api/host/rooms/{code}/questions",
        json={
            "prompt": "Active Q",
            "option_a": "Right",
            "option_b": "Wrong",
            "correct_option": "A",
            "activate_now": True,
        },
    ).get_json()
    q2 = host_client.post(
        f"/api/host/rooms/{code}/questions",
        json={
            "prompt": "Inactive Q",
            "option_a": "One",
            "option_b": "Two",
            "correct_option": "B",
            "activate_now": False,
        },
    ).get_json()

    student_client, _ = _join_student(app, code, "Dana")

    # Student HTML view works
    assert student_client.get(f"/room/{code}").status_code == 200

    # Correct answer is hidden before voting
    pre_state = student_client.get(f"/api/rooms/{code}/state").get_json()
    assert "correct_option" not in pre_state["active_question"]

    # Voting on inactive question is rejected with 400
    bad_vote = student_client.post(
        f"/api/rooms/{code}/vote",
        json={"question_id": q2["id"], "selected_option": "B"},
    )
    assert bad_vote.status_code == 400

    # First vote succeeds
    ok_vote = student_client.post(
        f"/api/rooms/{code}/vote",
        json={"question_id": q1["id"], "selected_option": "A"},
    )
    assert ok_vote.status_code == 201
    assert ok_vote.get_json()["is_correct"] is True

    # Duplicate vote rejected with 409
    dup_vote = student_client.post(
        f"/api/rooms/{code}/vote",
        json={"question_id": q1["id"], "selected_option": "B"},
    )
    assert dup_vote.status_code == 409

    # Correct answer is revealed after voting
    post_state = student_client.get(f"/api/rooms/{code}/state").get_json()
    assert post_state["active_question"]["correct_option"] == "A"
    assert post_state["my_vote"]["selected_option"] == "A"


def test_leaderboard_ranks_by_correct_answers_and_speed(app, host_client):
    code = _create_room(host_client)
    q = host_client.post(
        f"/api/host/rooms/{code}/questions",
        json={
            "prompt": "Speed tiebreak question",
            "option_a": "Correct",
            "option_b": "Incorrect",
            "correct_option": "A",
            "activate_now": True,
        },
    ).get_json()

    # Backdate activated_at so we have deterministic response_time_ms ordering
    with app.app_context():
        question = db.session.get(Question, q["id"])
        question.activated_at = utcnow() - timedelta(seconds=10)
        db.session.commit()

    slow_client, slow_info = _join_student(app, code, "Slow Correct")
    fast_client, fast_info = _join_student(app, code, "Fast Correct")
    wrong_client, wrong_info = _join_student(app, code, "Fast Wrong")

    slow_client.post(f"/api/rooms/{code}/vote", json={"question_id": q["id"], "selected_option": "A"})
    fast_client.post(f"/api/rooms/{code}/vote", json={"question_id": q["id"], "selected_option": "A"})
    wrong_client.post(f"/api/rooms/{code}/vote", json={"question_id": q["id"], "selected_option": "B"})

    # Set explicit response times in DB to avoid flaky scheduler timing
    with app.app_context():
        v_slow = Vote.query.filter_by(participant_id=slow_info["participant_id"]).first()
        v_fast = Vote.query.filter_by(participant_id=fast_info["participant_id"]).first()
        v_wrong = Vote.query.filter_by(participant_id=wrong_info["participant_id"]).first()
        v_slow.response_time_ms = 5000
        v_fast.response_time_ms = 1200
        v_wrong.response_time_ms = 500
        db.session.commit()

    leaderboard = host_client.get(f"/api/rooms/{code}/state").get_json()["leaderboard"]
    assert [row["display_name"] for row in leaderboard] == [
        "Fast Correct",
        "Slow Correct",
        "Fast Wrong",
    ]
    assert leaderboard[0]["score"] > leaderboard[1]["score"] > leaderboard[2]["score"]


def test_qa_submission_upvoting_sorting_and_moderation(app, host_client):
    code = _create_room(host_client)
    s1, _ = _join_student(app, code, "Eve")
    s2, _ = _join_student(app, code, "Frank")

    qa1 = s1.post(
        f"/api/rooms/{code}/qa",
        json={"content": "First named question", "is_anonymous": False},
    ).get_json()
    assert qa1["author_name"] == "Eve"

    qa2 = s2.post(
        f"/api/rooms/{code}/qa",
        json={"content": "Second anonymous question", "is_anonymous": True},
    ).get_json()
    assert qa2["author_name"] == "Anonymous"

    # Both students upvote qa2 -> qa2 rises above qa1
    u1 = s1.post(f"/api/rooms/{code}/qa/{qa2['id']}/upvote").get_json()
    u2 = s2.post(f"/api/rooms/{code}/qa/{qa2['id']}/upvote").get_json()
    assert u1["has_upvoted"] is True and u1["upvotes_count"] == 1
    assert u2["has_upvoted"] is True and u2["upvotes_count"] == 2

    items = s1.get(f"/api/rooms/{code}/state").get_json()["qa_questions"]
    assert items[0]["id"] == qa2["id"]

    # Toggle upvote off for s1
    toggled = s1.post(f"/api/rooms/{code}/qa/{qa2['id']}/upvote").get_json()
    assert toggled["has_upvoted"] is False and toggled["upvotes_count"] == 1

    # Host pins qa1 and marks qa2 answered -> pinned qa1 floats to top
    mod1 = host_client.post(
        f"/api/host/rooms/{code}/qa/{qa1['id']}/moderate",
        json={"is_pinned": True},
    ).get_json()
    mod2 = host_client.post(
        f"/api/host/rooms/{code}/qa/{qa2['id']}/moderate",
        json={"is_answered": True},
    ).get_json()
    assert mod1["is_pinned"] is True
    assert mod2["is_answered"] is True

    final_items = host_client.get(f"/api/rooms/{code}/state").get_json()["qa_questions"]
    assert final_items[0]["id"] == qa1["id"]
    assert final_items[0]["is_pinned"] is True
    assert final_items[1]["is_answered"] is True


def test_local_csv_report_export_and_simulated_sns(app, host_client, capsys):
    code = _create_room(host_client, "Export Demo Room")
    q = host_client.post(
        f"/api/host/rooms/{code}/questions",
        json={
            "prompt": "Report question?",
            "option_a": "Yes",
            "option_b": "No",
            "correct_option": "A",
            "activate_now": True,
        },
    ).get_json()

    student, _ = _join_student(app, code, "Grace")
    student.post(f"/api/rooms/{code}/vote", json={"question_id": q["id"], "selected_option": "A"})
    student.post(f"/api/rooms/{code}/qa", json={"content": "Is CSV ready?", "is_anonymous": False})

    resp = host_client.post(f"/api/host/rooms/{code}/export")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "local"
    assert data["download_url"].startswith("/static/reports/")
    assert data["filename"].startswith(f"{code}_")

    csv_path = os.path.join(app.config["LOCAL_REPORTS_DIR"], data["filename"])
    assert os.path.isfile(csv_path)
    with open(csv_path, "r", encoding="utf-8") as handle:
        content = handle.read()
    assert "SESSION SUMMARY" in content
    assert "Export Demo Room" in content
    assert "Grace" in content
    assert "Report question?" in content
    assert "Is CSV ready?" in content

    # Verify simulated SNS notification printed to stdout
    captured = capsys.readouterr()
    assert "[SIMULATED SNS NOTIFICATION]" in captured.out
    assert data["download_url"] in captured.out

    # Verify download route serves the generated CSV
    dl = host_client.get(data["download_url"])
    assert dl.status_code == 200
    assert b"SESSION SUMMARY" in dl.data


def test_normalize_domain_and_lambda_handler_mocked(monkeypatch):
    assert normalize_domain("https://d123.cloudfront.net/") == "d123.cloudfront.net"
    assert normalize_domain("http://d123.cloudfront.net///") == "d123.cloudfront.net"
    assert normalize_domain("  d123.cloudfront.net/  ") == "d123.cloudfront.net"

    monkeypatch.setenv("S3_BUCKET", "my-reports-bucket")
    monkeypatch.setenv("CLOUDFRONT_DOMAIN", "https://d999abc.cloudfront.net/")
    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:aws:sns:us-east-1:123456789012:quiz-reports")
    monkeypatch.setenv("AWS_REGION", "us-east-1")

    fake_s3 = MagicMock()
    fake_sns = MagicMock()

    def client_factory(service_name, **kwargs):
        if service_name == "s3":
            return fake_s3
        if service_name == "sns":
            return fake_sns
        raise AssertionError(f"Unexpected boto3 service: {service_name}")

    with patch("lambda_function.boto3.client", side_effect=client_factory):
        result = lambda_handler(
            {
                "room_code": "CLOUD1",
                "room_title": "AWS Demo",
                "participant_count": 2,
                "leaderboard": [],
                "questions": [],
                "qa_questions": [],
            },
            None,
        )

    assert result["statusCode"] == 200
    assert result["s3_key"].startswith("reports/CLOUD1_")
    assert result["download_url"] == f"https://d999abc.cloudfront.net/{result['s3_key']}"
    assert result["sns_notified"] is True
    fake_s3.put_object.assert_called_once()
    fake_sns.publish.assert_called_once()


def test_aws_export_handles_lambda_success_and_function_error():
    cfg = {
        "USE_AWS": True,
        "AWS_REGION": "us-east-1",
        "LAMBDA_FUNCTION_NAME": "quiz-report-fn",
        "CLOUDFRONT_DOMAIN": "https://d555.cloudfront.net/",
    }
    payload = {"room_code": "CLOUD1", "room_title": "Demo"}

    # Success path
    ok_client = MagicMock()
    ok_body = json.dumps(
        {
            "statusCode": 200,
            "s3_key": "reports/CLOUD1_20261225.csv",
            "filename": "CLOUD1_20261225.csv",
            "sns_notified": True,
        }
    ).encode("utf-8")
    ok_client.invoke.return_value = {"Payload": io.BytesIO(ok_body)}

    with patch("aws_services.boto3.client", return_value=ok_client):
        res = export_session_report(payload, cfg)
    assert res["mode"] == "aws"
    assert res["download_url"] == "https://d555.cloudfront.net/reports/CLOUD1_20261225.csv"
    assert res["sns_notified"] is True

    # FunctionError path
    err_client = MagicMock()
    err_body = json.dumps(
        {"errorType": "AccessDenied", "errorMessage": "Role lacks s3:PutObject"}
    ).encode("utf-8")
    err_client.invoke.return_value = {
        "FunctionError": "Unhandled",
        "Payload": io.BytesIO(err_body),
    }

    with patch("aws_services.boto3.client", return_value=err_client):
        with pytest.raises(RuntimeError, match="AccessDenied: Role lacks s3:PutObject"):
            export_session_report(payload, cfg)
