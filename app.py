"""Live Classroom Quiz & Audience Q&A Platform (Slido / Kahoot Lite).

Stateless Flask application designed to run locally with SQLite (USE_AWS=false)
or across multiple EC2 instances behind an AWS ALB with RDS MySQL and Lambda
report generation (USE_AWS=true).
"""

import hmac
import secrets
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from aws_services import build_session_payload, export_session_report, get_ec2_metadata
from config import build_config_from_env
from models import Participant, QAQuestion, QAUpvote, Question, Room, Vote, db, utcnow

ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
VALID_OPTIONS = ("A", "B", "C", "D")


def _generate_room_code() -> str:
    """Generate a unique 6-character uppercase room code."""
    for _ in range(50):
        code = "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(6))
        if not Room.query.filter_by(code=code).first():
            return code
    raise RuntimeError("Unable to generate a unique room code.")


def _serialize_question(question: Question, include_correct: bool = True) -> dict:
    """Serialize a question with live vote counts and percentages."""
    options = question.options_dict()
    rows = (
        db.session.query(Vote.selected_option, func.count(Vote.id))
        .filter(Vote.question_id == question.id)
        .group_by(Vote.selected_option)
        .all()
    )
    raw_counts = {opt: int(cnt) for opt, cnt in rows}
    counts = {key: raw_counts.get(key, 0) for key in options}
    total_votes = sum(counts.values())
    percentages = {
        key: round((counts[key] / total_votes) * 100, 1) if total_votes > 0 else 0.0
        for key in options
    }

    data = {
        "id": question.id,
        "prompt": question.prompt,
        "options": options,
        "is_active": question.is_active,
        "activated_at": question.activated_at.isoformat() if question.activated_at else None,
        "total_votes": total_votes,
        "counts": counts,
        "percentages": percentages,
        "is_graded": bool(question.correct_option),
    }
    if include_correct:
        data["correct_option"] = question.correct_option
    return data


def _compute_leaderboard(room_id: int) -> list[dict]:
    """Compute live leaderboard ranked by correct answers, speed-weighted score, and avg speed."""
    participants = (
        Participant.query.filter_by(room_id=room_id)
        .order_by(Participant.joined_at.asc())
        .all()
    )
    if not participants:
        return []

    stats = {
        p.id: {
            "participant_id": p.id,
            "display_name": p.display_name,
            "correct_answers": 0,
            "total_votes": 0,
            "score": 0,
            "total_response_ms": 0,
            "joined_at": p.joined_at,
        }
        for p in participants
    }

    votes = (
        Vote.query.join(Participant, Vote.participant_id == Participant.id)
        .filter(Participant.room_id == room_id)
        .all()
    )
    for vote in votes:
        entry = stats.get(vote.participant_id)
        if not entry:
            continue
        entry["total_votes"] += 1
        entry["total_response_ms"] += max(0, int(vote.response_time_ms or 0))
        if vote.is_correct:
            entry["correct_answers"] += 1
            speed_bonus = max(0, 500 - int(max(0, vote.response_time_ms or 0) / 100))
            entry["score"] += 1000 + speed_bonus

    rows = []
    for entry in stats.values():
        avg_ms = (
            int(round(entry["total_response_ms"] / entry["total_votes"]))
            if entry["total_votes"] > 0
            else 0
        )
        rows.append(
            {
                "participant_id": entry["participant_id"],
                "display_name": entry["display_name"],
                "score": entry["score"],
                "correct_answers": entry["correct_answers"],
                "total_votes": entry["total_votes"],
                "avg_response_ms": avg_ms,
                "_joined_at": entry["joined_at"],
            }
        )

    rows.sort(
        key=lambda r: (
            -r["correct_answers"],
            -r["score"],
            r["avg_response_ms"] if r["total_votes"] > 0 else 10**9,
            -r["total_votes"],
            r["_joined_at"],
        )
    )

    leaderboard = []
    for idx, row in enumerate(rows, start=1):
        row.pop("_joined_at", None)
        row["rank"] = idx
        leaderboard.append(row)
    return leaderboard


def _get_room_or_404(code: str) -> Room:
    normalized = (code or "").strip().upper()
    room = Room.query.filter_by(code=normalized).first()
    if not room:
        abort(404)
    return room


def _get_current_participant(room: Room) -> Participant | None:
    token = request.headers.get("X-Participant-Token", "").strip()
    if not token and request.method in {"POST", "PUT", "PATCH"} and request.is_json:
        body = request.get_json(silent=True) or {}
        token = str(body.get("session_token", "")).strip()
    if not token:
        tokens = session.get("participant_tokens") or {}
        token = str(tokens.get(room.code, "")).strip()
    if not token:
        return None
    return Participant.query.filter_by(room_id=room.id, session_token=token).first()


def _is_host() -> bool:
    return session.get("is_host") is True


def _host_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _is_host():
            if request.path.startswith("/api/"):
                return jsonify({"error": "Host authentication required."}), 401
            return redirect(url_for("host_login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    flask_app = Flask(__name__)
    flask_app.config.from_mapping(build_config_from_env())

    if test_config:
        flask_app.config.update(test_config)

    # Static per-process EC2 instance metadata (never used for mutable session state).
    ec2_meta = flask_app.config.get("EC2_META") or get_ec2_metadata()
    flask_app.extensions["ec2_meta"] = ec2_meta

    db.init_app(flask_app)

    @flask_app.context_processor
    def inject_globals():
        return {
            "ec2_meta": flask_app.extensions["ec2_meta"],
            "use_aws": flask_app.config.get("USE_AWS", False),
            "is_host": _is_host(),
        }

    @flask_app.after_request
    def attach_instance_headers(response):
        meta = flask_app.extensions["ec2_meta"]
        response.headers["X-Instance-Id"] = meta.get("instance_id", "Local Machine")
        response.headers["X-Availability-Zone"] = meta.get("availability_zone", "local")
        return response

    # ------------------------------------------------------------------
    # Health check (ALB target group)
    # ------------------------------------------------------------------
    @flask_app.route("/health")
    def health():
        return jsonify({"status": "healthy"}), 200

    # Serve generated local reports even if LOCAL_REPORTS_DIR is overridden in tests.
    @flask_app.route("/static/reports/<path:filename>")
    def download_local_report(filename: str):
        return send_from_directory(
            flask_app.config["LOCAL_REPORTS_DIR"], filename, as_attachment=True
        )

    # ------------------------------------------------------------------
    # Landing & Student Join
    # ------------------------------------------------------------------
    @flask_app.route("/")
    def index():
        prefill_code = (request.args.get("code") or "").strip().upper()[:6]
        return render_template("index.html", prefill_code=prefill_code)

    @flask_app.route("/join", methods=["POST"])
    def join_room():
        is_json = request.is_json
        data = request.get_json(silent=True) if is_json else request.form

        code = str((data or {}).get("room_code", "")).strip().upper()
        display_name = str((data or {}).get("display_name", "")).strip()

        if len(code) != 6:
            msg = "Please enter a valid 6-character Room Code."
            if is_json:
                return jsonify({"error": msg}), 400
            flash(msg, "danger")
            return redirect(url_for("index", code=code))

        if not display_name:
            msg = "Please enter your Display Name to join."
            if is_json:
                return jsonify({"error": msg}), 400
            flash(msg, "danger")
            return redirect(url_for("index", code=code))

        display_name = display_name[:80]
        room = Room.query.filter_by(code=code).first()
        if not room:
            msg = f"Room '{code}' was not found. Double-check the code with your host."
            if is_json:
                return jsonify({"error": msg}), 404
            flash(msg, "danger")
            return redirect(url_for("index", code=code))

        participant = Participant(room_id=room.id, display_name=display_name)
        db.session.add(participant)
        db.session.commit()

        tokens = dict(session.get("participant_tokens") or {})
        tokens[room.code] = participant.session_token
        session["participant_tokens"] = tokens
        session.modified = True

        redirect_url = url_for("student_room", code=room.code)
        if is_json:
            return (
                jsonify(
                    {
                        "participant_id": participant.id,
                        "session_token": participant.session_token,
                        "room_code": room.code,
                        "display_name": participant.display_name,
                        "redirect_url": redirect_url,
                    }
                ),
                201,
            )
        return redirect(redirect_url)

    @flask_app.route("/room/<code>")
    def student_room(code: str):
        room = _get_room_or_404(code)
        participant = _get_current_participant(room)
        if not participant:
            flash("Enter your display name to join this classroom session.", "info")
            return redirect(url_for("index", code=room.code))
        return render_template("student_room.html", room=room, participant=participant)

    # ------------------------------------------------------------------
    # Host Auth & Dashboard
    # ------------------------------------------------------------------
    @flask_app.route("/host/login", methods=["GET", "POST"])
    def host_login():
        if _is_host() and request.method == "GET":
            return redirect(url_for("host_dashboard"))

        if request.method == "POST":
            password = request.form.get("password", "")
            expected = str(flask_app.config.get("HOST_PASSWORD", ""))
            if expected and hmac.compare_digest(password, expected):
                session["is_host"] = True
                next_url = request.args.get("next") or ""
                if next_url.startswith("/") and not next_url.startswith("//"):
                    return redirect(next_url)
                return redirect(url_for("host_dashboard"))
            flash("Invalid host password. Please try again.", "danger")
        return render_template("host_login.html")

    @flask_app.route("/host/logout", methods=["POST"])
    def host_logout():
        session.pop("is_host", None)
        flash("Signed out of Host Dashboard.", "info")
        return redirect(url_for("index"))

    @flask_app.route("/host")
    @_host_required
    def host_dashboard():
        rooms = Room.query.order_by(Room.created_at.desc()).all()
        room_cards = []
        for r in rooms:
            active_q = r.questions.filter_by(is_active=True).first()
            room_cards.append(
                {
                    "room": r,
                    "participant_count": r.participants.count(),
                    "question_count": r.questions.count(),
                    "qa_count": r.qa_questions.count(),
                    "has_active_question": active_q is not None,
                }
            )
        return render_template("host_dashboard.html", room_cards=room_cards)

    @flask_app.route("/host/rooms", methods=["POST"])
    @_host_required
    def create_room():
        title = (request.form.get("title") or "").strip()[:150] or "Untitled Classroom Session"
        room = Room(code=_generate_room_code(), title=title)
        db.session.add(room)
        db.session.commit()
        flash(f"Created session '{room.title}' with Room Code {room.code}.", "success")
        return redirect(url_for("host_room", code=room.code))

    @flask_app.route("/host/room/<code>")
    @_host_required
    def host_room(code: str):
        room = _get_room_or_404(code)
        return render_template("host_room.html", room=room)

    # ------------------------------------------------------------------
    # Stateless Polling & Student Interaction APIs
    # ------------------------------------------------------------------
    @flask_app.route("/api/rooms/<code>/state")
    def api_room_state(code: str):
        room = _get_room_or_404(code)
        is_host = _is_host()
        participant = _get_current_participant(room)

        active_q = (
            Question.query.filter_by(room_id=room.id, is_active=True)
            .order_by(Question.id.desc())
            .first()
        )

        my_vote = None
        if active_q and participant:
            vote_obj = Vote.query.filter_by(
                question_id=active_q.id, participant_id=participant.id
            ).first()
            if vote_obj:
                my_vote = {
                    "selected_option": vote_obj.selected_option,
                    "is_correct": vote_obj.is_correct,
                    "response_time_ms": vote_obj.response_time_ms,
                }

        active_question_payload = None
        if active_q:
            reveal_correct = is_host or (my_vote is not None)
            active_question_payload = _serialize_question(active_q, include_correct=reveal_correct)

        leaderboard = _compute_leaderboard(room.id)
        my_rank = None
        if participant:
            for row in leaderboard:
                if row["participant_id"] == participant.id:
                    my_rank = row
                    break

        upvoted_ids: set[int] = set()
        if participant:
            upvoted_rows = (
                db.session.query(QAUpvote.qa_question_id)
                .join(QAQuestion, QAUpvote.qa_question_id == QAQuestion.id)
                .filter(
                    QAQuestion.room_id == room.id,
                    QAUpvote.participant_id == participant.id,
                )
                .all()
            )
            upvoted_ids = {r[0] for r in upvoted_rows}

        qa_items = (
            QAQuestion.query.filter_by(room_id=room.id)
            .order_by(
                QAQuestion.is_pinned.desc(),
                QAQuestion.upvotes_count.desc(),
                QAQuestion.created_at.asc(),
            )
            .all()
        )
        qa_payload = [
            {
                "id": item.id,
                "author_name": item.author_name,
                "is_anonymous": item.is_anonymous,
                "content": item.content,
                "upvotes_count": item.upvotes_count,
                "is_pinned": item.is_pinned,
                "is_answered": item.is_answered,
                "created_at": item.created_at.strftime("%H:%M UTC"),
                "has_upvoted": item.id in upvoted_ids,
            }
            for item in qa_items
        ]

        response_data = {
            "room": {
                "code": room.code,
                "title": room.title,
                "participant_count": room.participants.count(),
            },
            "active_question": active_question_payload,
            "my_vote": my_vote,
            "my_participant_id": participant.id if participant else None,
            "my_rank": my_rank,
            "leaderboard": leaderboard[:20],
            "leaderboard_total": len(leaderboard),
            "qa_questions": qa_payload,
            "server_meta": flask_app.extensions["ec2_meta"],
        }

        if is_host:
            all_qs = (
                Question.query.filter_by(room_id=room.id)
                .order_by(Question.order_index.asc(), Question.id.asc())
                .all()
            )
            response_data["all_questions"] = [
                _serialize_question(q, include_correct=True) for q in all_qs
            ]

        return jsonify(response_data), 200

    @flask_app.route("/api/rooms/<code>/vote", methods=["POST"])
    def api_submit_vote(code: str):
        room = _get_room_or_404(code)
        participant = _get_current_participant(room)
        if not participant:
            return jsonify({"error": "Please join this room before voting."}), 401

        body = request.get_json(silent=True) or {}
        question_id = body.get("question_id")
        selected = str(body.get("selected_option", "")).strip().upper()

        if not question_id or selected not in VALID_OPTIONS:
            return jsonify({"error": "Invalid question_id or selected_option."}), 400

        question = Question.query.filter_by(id=question_id, room_id=room.id).first()
        if not question:
            return jsonify({"error": "Question not found in this room."}), 404
        if not question.is_active:
            return jsonify({"error": "Voting is closed for this question."}), 400

        valid_choices = question.options_dict()
        if selected not in valid_choices:
            return jsonify({"error": f"Option '{selected}' is not available for this question."}), 400

        existing = Vote.query.filter_by(
            question_id=question.id, participant_id=participant.id
        ).first()
        if existing:
            return jsonify({"error": "You have already voted on this question."}), 409

        now = utcnow()
        if question.activated_at:
            delta_ms = int((now - question.activated_at).total_seconds() * 1000)
            response_time_ms = max(0, delta_ms)
        else:
            response_time_ms = 0

        is_correct = bool(question.correct_option and selected == question.correct_option)

        vote = Vote(
            question_id=question.id,
            participant_id=participant.id,
            selected_option=selected,
            is_correct=is_correct,
            response_time_ms=response_time_ms,
        )
        db.session.add(vote)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return jsonify({"error": "You have already voted on this question."}), 409

        return (
            jsonify(
                {
                    "vote_id": vote.id,
                    "question_id": question.id,
                    "selected_option": selected,
                    "is_correct": is_correct,
                    "is_graded": bool(question.correct_option),
                    "correct_option": question.correct_option,
                    "response_time_ms": response_time_ms,
                }
            ),
            201,
        )

    @flask_app.route("/api/rooms/<code>/qa", methods=["POST"])
    def api_submit_qa(code: str):
        room = _get_room_or_404(code)
        participant = _get_current_participant(room)
        if not participant:
            return jsonify({"error": "Please join this room before posting a question."}), 401

        body = request.get_json(silent=True) or {}
        content = str(body.get("content", "")).strip()
        is_anonymous = bool(body.get("is_anonymous", False))

        if not content:
            return jsonify({"error": "Question text cannot be empty."}), 400
        if len(content) > 500:
            return jsonify({"error": "Question text must be 500 characters or fewer."}), 400

        qa = QAQuestion(
            room_id=room.id,
            author_name="Anonymous" if is_anonymous else participant.display_name,
            is_anonymous=is_anonymous,
            content=content,
            upvotes_count=0,
        )
        db.session.add(qa)
        db.session.commit()

        return (
            jsonify(
                {
                    "id": qa.id,
                    "author_name": qa.author_name,
                    "is_anonymous": qa.is_anonymous,
                    "content": qa.content,
                    "upvotes_count": qa.upvotes_count,
                    "is_pinned": qa.is_pinned,
                    "is_answered": qa.is_answered,
                }
            ),
            201,
        )

    @flask_app.route("/api/rooms/<code>/qa/<int:qa_id>/upvote", methods=["POST"])
    def api_toggle_upvote(code: str, qa_id: int):
        room = _get_room_or_404(code)
        participant = _get_current_participant(room)
        if not participant:
            return jsonify({"error": "Please join this room to upvote questions."}), 401

        qa = QAQuestion.query.filter_by(id=qa_id, room_id=room.id).first()
        if not qa:
            return jsonify({"error": "Q&A question not found."}), 404

        existing = QAUpvote.query.filter_by(
            qa_question_id=qa.id, participant_id=participant.id
        ).first()
        if existing:
            db.session.delete(existing)
            qa.upvotes_count = max(0, qa.upvotes_count - 1)
            has_upvoted = False
        else:
            db.session.add(QAUpvote(qa_question_id=qa.id, participant_id=participant.id))
            qa.upvotes_count = qa.upvotes_count + 1
            has_upvoted = True

        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            # Re-read authoritative state on concurrent toggle race.
            qa = QAQuestion.query.filter_by(id=qa_id, room_id=room.id).first()
            has_upvoted = (
                QAUpvote.query.filter_by(
                    qa_question_id=qa.id, participant_id=participant.id
                ).first()
                is not None
            )

        return (
            jsonify(
                {
                    "qa_id": qa.id,
                    "upvotes_count": qa.upvotes_count,
                    "has_upvoted": has_upvoted,
                }
            ),
            200,
        )

    # ------------------------------------------------------------------
    # Host Management & Report Export APIs
    # ------------------------------------------------------------------
    @flask_app.route("/api/host/rooms/<code>/questions", methods=["POST"])
    @_host_required
    def api_add_question(code: str):
        room = _get_room_or_404(code)
        body = request.get_json(silent=True) or {}

        prompt = str(body.get("prompt", "")).strip()[:500]
        option_a = str(body.get("option_a", "")).strip()[:200]
        option_b = str(body.get("option_b", "")).strip()[:200]
        option_c = str(body.get("option_c", "")).strip()[:200] or None
        option_d = str(body.get("option_d", "")).strip()[:200] or None
        correct_raw = str(body.get("correct_option", "") or "").strip().upper()
        correct_option = correct_raw if correct_raw else None
        activate_now = bool(body.get("activate_now", False))

        if not prompt or not option_a or not option_b:
            return (
                jsonify({"error": "Prompt, Option A, and Option B are required."}),
                400,
            )

        available = {"A": option_a, "B": option_b}
        if option_c:
            available["C"] = option_c
        if option_d:
            available["D"] = option_d

        if correct_option is not None and correct_option not in available:
            return (
                jsonify({"error": "Correct option must match one of the provided options."}),
                400,
            )

        max_order = (
            db.session.query(func.coalesce(func.max(Question.order_index), 0))
            .filter(Question.room_id == room.id)
            .scalar()
        )

        if activate_now:
            Question.query.filter_by(room_id=room.id, is_active=True).update({"is_active": False})

        question = Question(
            room_id=room.id,
            prompt=prompt,
            option_a=option_a,
            option_b=option_b,
            option_c=option_c,
            option_d=option_d,
            correct_option=correct_option,
            is_active=activate_now,
            activated_at=utcnow() if activate_now else None,
            order_index=int(max_order) + 1,
        )
        db.session.add(question)
        db.session.commit()
        return jsonify(_serialize_question(question, include_correct=True)), 201

    @flask_app.route("/api/host/rooms/<code>/questions/<int:q_id>/activate", methods=["POST"])
    @_host_required
    def api_activate_question(code: str, q_id: int):
        room = _get_room_or_404(code)
        question = Question.query.filter_by(id=q_id, room_id=room.id).first()
        if not question:
            return jsonify({"error": "Question not found in this room."}), 404

        Question.query.filter_by(room_id=room.id, is_active=True).update({"is_active": False})
        question.is_active = True
        question.activated_at = utcnow()
        db.session.commit()
        return jsonify(_serialize_question(question, include_correct=True)), 200

    @flask_app.route("/api/host/rooms/<code>/questions/close", methods=["POST"])
    @_host_required
    def api_close_voting(code: str):
        room = _get_room_or_404(code)
        Question.query.filter_by(room_id=room.id, is_active=True).update({"is_active": False})
        db.session.commit()
        return jsonify({"status": "closed"}), 200

    @flask_app.route("/api/host/rooms/<code>/qa/<int:qa_id>/moderate", methods=["POST"])
    @_host_required
    def api_moderate_qa(code: str, qa_id: int):
        room = _get_room_or_404(code)
        qa = QAQuestion.query.filter_by(id=qa_id, room_id=room.id).first()
        if not qa:
            return jsonify({"error": "Q&A question not found."}), 404

        body = request.get_json(silent=True) or {}
        if "is_pinned" in body:
            qa.is_pinned = bool(body["is_pinned"])
        if "is_answered" in body:
            qa.is_answered = bool(body["is_answered"])
        db.session.commit()

        return (
            jsonify(
                {
                    "id": qa.id,
                    "is_pinned": qa.is_pinned,
                    "is_answered": qa.is_answered,
                }
            ),
            200,
        )

    @flask_app.route("/api/host/rooms/<code>/export", methods=["POST"])
    @_host_required
    def api_export_report(code: str):
        room = _get_room_or_404(code)
        leaderboard = _compute_leaderboard(room.id)
        questions = (
            Question.query.filter_by(room_id=room.id)
            .order_by(Question.order_index.asc(), Question.id.asc())
            .all()
        )
        questions_data = [_serialize_question(q, include_correct=True) for q in questions]
        qa_items = (
            QAQuestion.query.filter_by(room_id=room.id)
            .order_by(
                QAQuestion.is_pinned.desc(),
                QAQuestion.upvotes_count.desc(),
                QAQuestion.created_at.asc(),
            )
            .all()
        )
        qa_data = [
            {
                "id": item.id,
                "author_name": item.author_name,
                "is_anonymous": item.is_anonymous,
                "content": item.content,
                "upvotes_count": item.upvotes_count,
                "is_pinned": item.is_pinned,
                "is_answered": item.is_answered,
                "created_at": item.created_at.strftime("%Y-%m-%d %H:%M UTC"),
            }
            for item in qa_items
        ]

        payload = build_session_payload(
            room=room,
            participant_count=room.participants.count(),
            leaderboard=leaderboard,
            questions_data=questions_data,
            qa_data=qa_data,
        )

        try:
            result = export_session_report(payload, flask_app.config)
            return jsonify(result), 200
        except Exception as exc:
            flask_app.logger.exception("Report export failed for room %s", room.code)
            return jsonify({"error": str(exc)}), 502

    with flask_app.app_context():
        db.create_all()

    return flask_app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=not app.config["USE_AWS"])
