"""SQLAlchemy models for fully stateless classroom quiz and Q&A persistence."""

import uuid
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def utcnow() -> datetime:
    """Return timezone-naive UTC datetime for consistent SQLite and MySQL behavior."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Room(db.Model):
    __tablename__ = "rooms"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(6), unique=True, nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    participants = db.relationship(
        "Participant",
        back_populates="room",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    questions = db.relationship(
        "Question",
        back_populates="room",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    qa_questions = db.relationship(
        "QAQuestion",
        back_populates="room",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )


class Participant(db.Model):
    __tablename__ = "participants"

    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    display_name = db.Column(db.String(80), nullable=False)
    session_token = db.Column(
        db.String(64),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: uuid.uuid4().hex,
    )
    joined_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    room = db.relationship("Room", back_populates="participants")
    votes = db.relationship(
        "Vote",
        back_populates="participant",
        cascade="all, delete-orphan",
    )
    qa_upvotes = db.relationship(
        "QAUpvote",
        back_populates="participant",
        cascade="all, delete-orphan",
    )


class Question(db.Model):
    __tablename__ = "questions"

    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    prompt = db.Column(db.String(500), nullable=False)
    option_a = db.Column(db.String(200), nullable=False)
    option_b = db.Column(db.String(200), nullable=False)
    option_c = db.Column(db.String(200), nullable=True)
    option_d = db.Column(db.String(200), nullable=True)
    correct_option = db.Column(db.String(1), nullable=True)
    is_active = db.Column(db.Boolean, default=False, nullable=False, index=True)
    activated_at = db.Column(db.DateTime, nullable=True)
    order_index = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    room = db.relationship("Room", back_populates="questions")
    votes = db.relationship(
        "Vote",
        back_populates="question",
        cascade="all, delete-orphan",
    )

    def options_dict(self) -> dict[str, str]:
        """Return ordered dict of non-empty answer options."""
        opts = {"A": self.option_a, "B": self.option_b}
        if self.option_c and self.option_c.strip():
            opts["C"] = self.option_c.strip()
        if self.option_d and self.option_d.strip():
            opts["D"] = self.option_d.strip()
        return opts


class Vote(db.Model):
    __tablename__ = "votes"
    __table_args__ = (
        db.UniqueConstraint("question_id", "participant_id", name="uq_vote_question_participant"),
    )

    id = db.Column(db.Integer, primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id"), nullable=False, index=True)
    participant_id = db.Column(
        db.Integer, db.ForeignKey("participants.id"), nullable=False, index=True
    )
    selected_option = db.Column(db.String(1), nullable=False)
    is_correct = db.Column(db.Boolean, default=False, nullable=False)
    response_time_ms = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    question = db.relationship("Question", back_populates="votes")
    participant = db.relationship("Participant", back_populates="votes")


class QAQuestion(db.Model):
    __tablename__ = "qa_questions"

    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    author_name = db.Column(db.String(80), nullable=False)
    is_anonymous = db.Column(db.Boolean, default=False, nullable=False)
    content = db.Column(db.String(500), nullable=False)
    is_pinned = db.Column(db.Boolean, default=False, nullable=False)
    is_answered = db.Column(db.Boolean, default=False, nullable=False)
    upvotes_count = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    room = db.relationship("Room", back_populates="qa_questions")
    upvotes = db.relationship(
        "QAUpvote",
        back_populates="qa_question",
        cascade="all, delete-orphan",
    )


class QAUpvote(db.Model):
    __tablename__ = "qa_upvotes"
    __table_args__ = (
        db.UniqueConstraint(
            "qa_question_id", "participant_id", name="uq_qa_upvote_question_participant"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    qa_question_id = db.Column(
        db.Integer, db.ForeignKey("qa_questions.id"), nullable=False, index=True
    )
    participant_id = db.Column(
        db.Integer, db.ForeignKey("participants.id"), nullable=False, index=True
    )
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    qa_question = db.relationship("QAQuestion", back_populates="upvotes")
    participant = db.relationship("Participant", back_populates="qa_upvotes")
