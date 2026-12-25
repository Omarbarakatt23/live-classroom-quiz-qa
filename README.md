# ClassPulse Live — Classroom Quiz & Audience Q&A Platform

A real-time, stateless classroom polling, quiz, and audience Q&A web platform (inspired by Kahoot and Slido) built on **8 interconnected AWS services** in **`us-east-1`** for the **AASTMT Computer Engineering Cloud Computing Project (Fall 26-27)**.

---

## Team Members

| Name | Student ID |
| --- | --- |
| Omar Barakat | `232000485` |
| Omar Khaled | `2220000099` |
| Abdallah Nabil | `221003239` |
| Khaled Aboelmaaty | `221000954` |

---

## Key Features

### Student Experience (`/` and `/room/<code>`)
- **Zero-Friction Join**: Enter a 6-character room code and display name—no account registration required.
- **Live Poll / Quiz Tab**: Vote on active multiple-choice questions (`A`–`D`) with database-enforced single-vote protection, instant accuracy feedback, and speed-weighted live standings.
- **Audience Q&A Tab**: Post named or anonymous questions and upvote peer questions in real time.

### Instructor / Host Experience (`/host` and `/host/room/<code>`)
- **Password-Protected Console**: Create classroom sessions, inspect participant/question/Q&A counts, and manage rooms from one dashboard.
- **Live Projector Analytics**: Real-time Chart.js bar chart and speed + accuracy leaderboard refreshed via 2-second stateless polling.
- **Question & Q&A Moderation**: Add, launch, or close poll questions; pin key audience questions or mark them as answered.
- **One-Click Serverless CSV Export**: Invokes AWS Lambda to generate a 4-section session summary CSV (Session Summary, Leaderboard, Questions & Vote Breakdown, Audience Q&A), upload it to private S3, and deliver a CloudFront HTTPS link via SNS email.

### Cloud Observability
- **IMDSv2 Instance Footer Badge**: Every response displays the serving EC2 Instance ID and Availability Zone (plus `X-Instance-Id` and `X-Availability-Zone` headers), verifying round-robin load balancing across `us-east-1a` and `us-east-1b`. Outside EC2, it falls back cleanly to `Local Machine (local)`.

---

## AWS Architecture (`us-east-1`)

```mermaid
flowchart LR
    Clients["Students / Host Browser / load_test.py"] --> ALB["Application Load Balancer<br/>Port 80 • /health (alb-sg)"]
    ALB --> EC2A["EC2 Instance A<br/>us-east-1a • Flask + Gunicorn :5000 (ec2-sg)"]
    ALB --> EC2B["EC2 Instance B<br/>us-east-1b • Flask + Gunicorn :5000 (ec2-sg)"]
    EC2A --> RDS["Amazon RDS MySQL 8<br/>Port 3306 (rds-sg)"]
    EC2B --> RDS
    EC2A --> Lambda["AWS Lambda<br/>QuizReportGenerator (LabRole)"]
    EC2B --> Lambda
    Lambda --> S3["Amazon S3<br/>Private reports/*.csv"]
    S3 --> CF["Amazon CloudFront<br/>HTTPS via S3 OAC"]
    Lambda --> SNS["Amazon SNS<br/>Host Email Delivery"]
    CW["Amazon CloudWatch (ClassPulse-Monitor)<br/>ALB RequestCount • EC2 CPU • RDS Connections • Alarms"] -. monitors .- ALB
    CW -. monitors .- EC2A
    CW -. monitors .- EC2B
    CW -. monitors .- RDS
```

### Services Used

| # | AWS Service | Layer | Responsibility |
| --- | --- | --- | --- |
| 1 | **Amazon EC2 (x2)** | Compute | Stateless Flask + Gunicorn servers across `us-east-1a` and `us-east-1b` |
| 2 | **Application Load Balancer** | Networking | Distributes HTTP traffic and runs `/health` automated failover |
| 3 | **Amazon RDS (MySQL 8)** | Database | Shared relational store for rooms, votes, leaderboards, and Q&A (`gp2`) |
| 4 | **AWS Lambda** | Serverless | Builds 4-section session CSV reports via `boto3` and `LabRole` |
| 5 | **Amazon S3** | Storage | Private bucket storing exported `reports/*.csv` files |
| 6 | **Amazon CloudFront** | CDN | Secure HTTPS edge delivery locked to private S3 via Origin Access Control (OAC) |
| 7 | **Amazon SNS** | Messaging | Emails CloudFront download links and CloudWatch CPU alarm alerts |
| 8 | **Amazon CloudWatch** | Observability | Dashboards, logs, RequestCount/CPU/RDS metrics, and high-CPU alarms |

**Sandbox IAM & Security Practices**:
- **Least-Privilege Security Group Chaining**: `alb-sg` (HTTP `:80` from Internet) → `ec2-sg` (TCP `:5000` from `alb-sg`) → `rds-sg` (MySQL `:3306` from `ec2-sg`).
- **Zero Static Keys**: EC2 authenticates via `LabInstanceProfile` and Lambda via `LabRole`—no `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` stored in `.env`.
- **Zero Open SSH**: Instances are managed privately through AWS Systems Manager (SSM) Session Manager.
- **Stateless Consistency**: Shared `SECRET_KEY` keeps signed cookie sessions valid across both EC2 instances without sticky sessions, while RDS unique constraints (`uq_vote_question_participant` and `uq_qa_upvote_question_participant`) prevent duplicate votes and upvotes under concurrent writes.

---

## Repository Structure

```text
live-classroom-quiz-qa/
├── app.py                                           # Stateless Flask app, pages, and REST APIs
├── aws_services.py                                  # IMDSv2 metadata lookup & dual-mode CSV export
├── config.py                                        # Environment config (SQLite vs. RDS MySQL)
├── models.py                                        # SQLAlchemy schema & unique vote/upvote constraints
├── lambda_function.py                               # Standalone AWS Lambda CSV -> S3 -> CloudFront -> SNS
├── seed.py                                          # Idempotent demo room seeder (CLOUD1)
├── load_test.py                                     # Multi-threaded concurrent student stress tester
├── deploy_ec2.sh                                    # Amazon Linux 2023 deployment script (Gunicorn)
├── requirements.txt                                 # Python dependencies
├── .env.example                                     # Environment variable template (no static AWS keys)
├── static/
│   ├── css/style.css                                # Custom styling
│   ├── js/host.js                                   # Host dashboard polling & Chart.js rendering
│   ├── js/student.js                                # Student quiz voting & Q&A polling
│   └── reports/                                     # Local CSV exports when USE_AWS=false
├── templates/                                       # Jinja2 HTML templates
├── tests/
│   └── test_app.py                                  # Automated pytest test suite
└── ClassPulse Live - Cloud Computing Proposal.pptx  # 14-slide project proposal deck with live snapshots
```

---

## Local Development (`USE_AWS=false`)

Runs out of the box with **SQLite** and saves CSV reports locally under `static/reports/` while printing a simulated SNS notification to the terminal.

```bash
# 1. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment (defaults to USE_AWS=false)
cp .env.example .env

# 4. Seed demo room CLOUD1 (idempotent)
python seed.py

# 5. Start the Flask development server
python app.py
```

Open `http://127.0.0.1:5000` (student join) or `http://127.0.0.1:5000/host` (host login using your `HOST_PASSWORD` from `.env`).

### Run Tests

```bash
pytest -v
```

---

## AWS EC2 & Lambda Deployment (`USE_AWS=true`)

1. **Provision AWS resources in `us-east-1`**:
   - RDS MySQL 8 instance inside private subnets allowing TCP `:3306` from `ec2-sg`.
   - Private S3 bucket (`reports/*.csv`) locked to a CloudFront distribution via Origin Access Control (OAC).
   - SNS topic with an email subscription for report delivery and alarms.
   - AWS Lambda function running `lambda_function.py` with `LabRole` and environment variables:
     - `S3_BUCKET`, `CLOUDFRONT_DOMAIN`, `SNS_TOPIC_ARN`, `AWS_REGION=us-east-1`
   - Two Amazon Linux 2023 EC2 instances (`us-east-1a` and `us-east-1b`) attached to `LabInstanceProfile` behind an Application Load Balancer pointing at `/health`.
2. **Configure `.env` on every EC2 instance** (copy from `.env.example`):
   - Set `USE_AWS=true`, RDS credentials (`DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_NAME`), `LAMBDA_FUNCTION_NAME`, `CLOUDFRONT_DOMAIN`, and a strong `HOST_PASSWORD`.
   - Use the **exact same `SECRET_KEY`** on all EC2 instances so Flask sessions work seamlessly across Availability Zones.
3. **Deploy with `deploy_ec2.sh`**:
   ```bash
   chmod +x deploy_ec2.sh
   ./deploy_ec2.sh
   ```
   (Optionally run `.venv/bin/python seed.py` once to populate demo room `CLOUD1`.)

---

## Load Testing

Verify multi-AZ load balancing and concurrent write safety against a local server or your ALB DNS:

```bash
python load_test.py \
  --url http://<your-alb-dns>.us-east-1.elb.amazonaws.com \
  --room CLOUD1 \
  --students 50 \
  --workers 25 \
  --polls 3 \
  --qa
```

The script reports elapsed time, throughput (req/s), avg/p95 latency, vote success rate, and backend distribution across EC2 instances via the `X-Instance-Id` and `X-Availability-Zone` response headers.

---

## Proposal Presentation

The project proposal and architecture walkthrough (including live AWS application snapshots) is available in [`ClassPulse Live - Cloud Computing Proposal.pptx`](./ClassPulse%20Live%20-%20Cloud%20Computing%20Proposal.pptx).
