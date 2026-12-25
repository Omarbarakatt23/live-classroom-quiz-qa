"""Idempotent database seed script for the demo classroom room CLOUD1."""

from app import app
from models import Participant, QAQuestion, QAUpvote, Question, Room, Vote, db, utcnow

DEMO_ROOM_CODE = "CLOUD1"
DEMO_ROOM_TITLE = "AWS Cloud Computing Live Quiz"


def seed_demo_data() -> None:
    """Create tables and idempotently seed demo room CLOUD1 with quiz and Q&A data."""
    with app.app_context():
        db.create_all()

        existing = Room.query.filter_by(code=DEMO_ROOM_CODE).first()
        if existing:
            print(
                f"Demo room '{DEMO_ROOM_CODE}' already exists "
                f"({existing.participants.count()} participants, "
                f"{existing.questions.count()} questions, "
                f"{existing.qa_questions.count()} Q&A entries). Skipping seed."
            )
            return

        room = Room(code=DEMO_ROOM_CODE, title=DEMO_ROOM_TITLE)
        db.session.add(room)
        db.session.flush()

        now = utcnow()
        q1 = Question(
            room_id=room.id,
            prompt="When running 2 EC2 instances behind an ALB without sticky sessions, where should session and vote state be stored?",
            option_a="In a global Python dictionary inside app.py",
            option_b="In a shared database like Amazon RDS MySQL",
            option_c="In a local text file on /tmp of each EC2 instance",
            option_d="Inside browser localStorage only",
            correct_option="B",
            is_active=True,
            activated_at=now,
            order_index=1,
        )
        q2 = Question(
            room_id=room.id,
            prompt="What is the primary benefit of enabling Amazon RDS Multi-AZ?",
            option_a="High availability with automatic standby failover",
            option_b="Unlimited horizontal read scaling across 15 replicas",
            option_c="Automatic conversion of SQL queries to NoSQL",
            option_d="Zero database storage charges",
            correct_option="A",
            is_active=False,
            order_index=2,
        )
        q3 = Question(
            room_id=room.id,
            prompt="Which serverless workflow generates and emails our end-of-class CSV report?",
            option_a="EC2 cron job writing to EBS and SSH email",
            option_b="Browser JavaScript writing directly to S3",
            option_c="AWS Lambda builds CSV -> uploads to S3 -> CloudFront link via SNS",
            option_d="Route 53 health check emailing the ALB target group",
            correct_option="C",
            is_active=False,
            order_index=3,
        )
        db.session.add_all([q1, q2, q3])
        db.session.flush()

        alice = Participant(room_id=room.id, display_name="Alice Chen")
        bob = Participant(room_id=room.id, display_name="Bob Martinez")
        charlie = Participant(room_id=room.id, display_name="Charlie Patel")
        db.session.add_all([alice, bob, charlie])
        db.session.flush()

        votes = [
            Vote(
                question_id=q1.id,
                participant_id=alice.id,
                selected_option="B",
                is_correct=True,
                response_time_ms=1800,
            ),
            Vote(
                question_id=q1.id,
                participant_id=bob.id,
                selected_option="B",
                is_correct=True,
                response_time_ms=3400,
            ),
            Vote(
                question_id=q1.id,
                participant_id=charlie.id,
                selected_option="A",
                is_correct=False,
                response_time_ms=2100,
            ),
        ]
        db.session.add_all(votes)

        qa1 = QAQuestion(
            room_id=room.id,
            author_name="Alice Chen",
            is_anonymous=False,
            content="How does the EC2 footer badge know its Instance ID and Availability Zone without hardcoding?",
            is_pinned=True,
            is_answered=False,
            upvotes_count=2,
        )
        qa2 = QAQuestion(
            room_id=room.id,
            author_name="Anonymous",
            is_anonymous=True,
            content="Why don't we put AWS_ACCESS_KEY_ID inside .env on EC2?",
            is_pinned=False,
            is_answered=False,
            upvotes_count=2,
        )
        qa3 = QAQuestion(
            room_id=room.id,
            author_name="Bob Martinez",
            is_anonymous=False,
            content="Can we run load_test.py against the ALB DNS to trigger CloudWatch metrics?",
            is_pinned=False,
            is_answered=False,
            upvotes_count=1,
        )
        qa4 = QAQuestion(
            room_id=room.id,
            author_name="Charlie Patel",
            is_anonymous=False,
            content="Does GET /health require authentication for the ALB target group?",
            is_pinned=False,
            is_answered=True,
            upvotes_count=1,
        )
        db.session.add_all([qa1, qa2, qa3, qa4])
        db.session.flush()

        db.session.add_all(
            [
                QAUpvote(qa_question_id=qa1.id, participant_id=bob.id),
                QAUpvote(qa_question_id=qa1.id, participant_id=charlie.id),
                QAUpvote(qa_question_id=qa2.id, participant_id=alice.id),
                QAUpvote(qa_question_id=qa2.id, participant_id=bob.id),
                QAUpvote(qa_question_id=qa3.id, participant_id=alice.id),
                QAUpvote(qa_question_id=qa4.id, participant_id=bob.id),
            ]
        )

        db.session.commit()
        print(
            f"Seeded demo room '{DEMO_ROOM_CODE}' ({DEMO_ROOM_TITLE}) with "
            "3 questions, 3 participants, 3 votes, and 4 Q&A entries."
        )


if __name__ == "__main__":
    seed_demo_data()
