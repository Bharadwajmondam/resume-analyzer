# Resume Analyzer — AI-Based Resume Ranking, Candidate & Filtering Platform

A full-stack talent screening web application built with **Python (Flask)**, **Boto3**, **Amazon DynamoDB**, **Amazon SNS**, **AWS IAM Roles & Instance Profiles**, and a responsive **HTML5 / CSS3 / JavaScript** frontend.

---

## 1. Project Overview

**Resume Analyzer** streamlines hiring by automatically parsing uploaded resumes (`.pdf`, `.docx`, `.txt`, `.md`, or pasted text), extracting structured candidate profiles, scoring them against customizable Job Descriptions with an explainable AI/NLP ranking engine, filtering and comparing finalists, and triggering real-time **Amazon SNS** alerts on key hiring events.

The application supports two cleanly separated runtime modes:
- **Local Demo Mode** (default when AWS resources/IAM credentials are unavailable): Persists all data in `instance/demo_data.json` with realistic sample jobs, candidates, and simulated SNS alert logs across restarts.
- **AWS Production Mode** (`APP_MODE=aws` or `auto` on EC2 with an attached IAM Instance Profile): Stores all application data in **Amazon DynamoDB** and publishes live hiring alerts to **Amazon SNS** using Boto3's default credential provider chain (**no hardcoded AWS keys**).

---

## 2. Problem Statement

> *AI-based resume ranking, candidate and filtering platform.*

Recruiting teams spend hours manually reviewing resumes with inconsistent criteria. Resume Analyzer solves this by applying consistent, weighted, explainable scoring across every applicant so recruiters and hiring managers immediately surface top-fit candidates, spot skill gaps, compare finalists side by side, and receive automated alerts.

---

## 3. Key Features

- **Executive Dashboard (`/`)** — KPI cards, score distribution bar chart, hiring pipeline funnel, top ranked candidates, job overview, top detected skills cloud, and recent SNS alerts.
- **Job Descriptions Management (`/jobs`)** — Full CRUD with required/preferred skill tag chips, minimum experience, education level, status (`Open`, `Paused`, `Closed`), and custom scoring weights (auto-re-scores linked candidates on update).
- **Batch Resume Upload & Analysis (`/analyze`)** — Drag-and-drop multiple `.pdf`, `.docx`, `.txt`, `.md` files or paste raw text (includes sample resume quick-fill). Extracts contact info, links, experience years, education, and skills.
- **Explainable AI Ranking Engine** (implemented in `app.py`):
  - **Skills Match** (default 40%): Canonical skill taxonomy (120+ skills with alias normalization) weighting required & preferred skills.
  - **Semantic / TF-IDF Fit** (default 25%): Stop-word-filtered, stemmed TF-IDF cosine similarity + keyword coverage recall.
  - **Experience Fit** (default 20%): Explicit years extraction and merged employment date-span calculation.
  - **Education & Resume Quality** (default 15%): Degree hierarchy fit + quantified metrics (`%`, `$`, `x`), action verbs, and completeness signals.
- **Candidate Pool & Filtering (`/candidates`)** — Live search, filter by Job, Status, Min Score slider, Min Experience, Education, and Skill; sort by score/skills/experience/date/name; Table & Card views; Bulk actions (Shortlist, Interview, Reject, Delete, Compare); CSV export respecting active filters.
- **Candidate AI Scorecard (`/candidates/<id>`)** — Circular score gauge, 4-dimension breakdown bars, strengths & gaps, matched vs. missing skills, highlighted resume text viewer, interview date scheduling, status stepper (triggers SNS alert), recruiter notes CRUD, and re-evaluation against any other job.
- **Side-by-Side Comparison (`/compare`)** — Compare 2–4 candidates head-to-head against any role with winner highlights, shared/unique skill overlap matrix, and an automated recommendation summary.
- **Amazon SNS Alerts & AWS Readiness (`/notifications`)** — Real-time view of active mode (`AWS Live` vs `Local Demo`), DynamoDB table statuses, IAM role identity check, configurable high-match threshold, test notification sender, and filterable notification log.

---

## 4. Technology Stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.11+, Flask 3.1 (single file: `app.py`) |
| Document Parsing | `pypdf` (PDF), `python-docx` (DOCX), UTF-8/Latin-1 (TXT/MD) |
| AI / NLP Scoring | Explainable TF-IDF Cosine Similarity, Skill Taxonomy & Regex Extraction |
| Frontend | HTML5, CSS3, Vanilla JavaScript (zero heavy framework/CDN chart deps) |
| AWS SDK | Boto3 / Botocore (default credential provider chain) |
| Database | Amazon DynamoDB (AWS Mode) / `instance/demo_data.json` (Local Demo Mode) |
| Notifications | Amazon SNS (AWS Mode) / Local Simulated SNS Log (Local Demo Mode) |
| Cloud Hosting | Amazon EC2 + Gunicorn (+ Nginx reverse proxy optional) |
| Access Control | AWS IAM Roles & EC2 Instance Profiles (least privilege) |

---

## 5. Project Folder Structure

```text
cv/
├── app.py                   # Single-file Flask backend, AI engine, DynamoDB & SNS adapters
├── requirements.txt         # Python dependencies
├── .env.example             # Non-secret environment variable template
├── .gitignore               # Ignores .venv, .env, caches, logs
├── iam-policy.json          # Least-privilege IAM policy for EC2 Instance Profile
├── setup_aws.sh             # AWS CLI script to provision DynamoDB tables + SNS topic
├── README.md                # Full project & AWS deployment guide
├── templates/
│   ├── base.html            # Shared responsive sidebar, topbar & mode badge
│   ├── index.html           # Dashboard overview
│   ├── jobs.html            # Job descriptions CRUD & weight settings
│   ├── analyze.html         # Multi-file upload & paste resume analyzer
│   ├── candidates.html      # Ranked candidates table/cards, filters & CSV export
│   ├── candidate_detail.html# AI scorecard, highlighted resume, notes & re-score
│   ├── compare.html         # Side-by-side candidate comparison matrix
│   └── notifications.html   # SNS notification log, test alert & AWS readiness
├── static/
│   ├── css/
│   │   └── style.css        # Modern responsive HR-Tech SaaS design system
│   ├── js/
│   │   └── script.js        # Frontend API client, charts, drag-drop, modals, toasts
│   └── images/
│       ├── logo.svg         # Brand vector logo / favicon
│       └── hero-analyzer.jpg# Generated SaaS hero illustration
└── instance/
    └── demo_data.json       # Persistent local demo storage (auto-seeded on first run)
```

---

## 6. Application Architecture

```mermaid
flowchart LR
  User["Recruiter / Hiring Manager"] --> Browser["Responsive Web UI (HTML5/CSS3/JS)"]
  Browser -->|"REST JSON / Multipart"| EC2["Amazon EC2 (Flask app.py + Gunicorn)"]
  EC2 --> Parser["Resume Parser (PDF/DOCX/TXT)"]
  Parser --> Engine["AI/NLP Ranking Engine"]
  EC2 -->|"IAM Instance Profile (Boto3)"| DDB["Amazon DynamoDB (3 Tables)"]
  EC2 -->|"IAM Instance Profile (Boto3)"| SNS["Amazon SNS Topic"]
  SNS --> Email["Hiring Team Subscribers (Email/SMS)"]
```

---

## 7. DynamoDB Table Design

| Environment Variable | Default Table Name | Partition Key | Sort Key | Global Secondary Index |
| --- | --- | --- | --- | --- |
| `DYNAMODB_JOBS_TABLE` | `resume-analyzer-jobs` | `job_id` (S) | — | — |
| `DYNAMODB_CANDIDATES_TABLE` | `resume-analyzer-candidates` | `job_id` (S) | `candidate_id` (S) | `CandidateIdIndex` (PK: `candidate_id`) |
| `DYNAMODB_NOTIFICATIONS_TABLE` | `resume-analyzer-notifications` | `event_id` (S) | `created_at` (S) | — |

### Key Attributes
- **Jobs:** `title`, `department`, `location`, `employment_type`, `salary_range`, `description`, `required_skills` (L), `preferred_skills` (L), `min_experience` (N), `education_level` (S), `weights` (M), `status` (S), `created_at`, `updated_at`.
- **Candidates:** `name`, `email`, `phone`, `location`, `linkedin`, `github`, `filename`, `file_type`, `resume_text`, `summary`, `years_experience`, `education_level`, `skills`, `matched_required`, `missing_required`, `matched_preferred`, `missing_preferred`, `scores` (M: `overall`, `skills`, `semantic`, `experience`, `education`, `quality`, `edu_quality`), `fit_label`, `strengths`, `gaps`, `status`, `interview_date`, `notes`, `created_at`, `updated_at`.
- **Notifications:** `event_type`, `subject`, `message`, `recipient`, `candidate_id`, `job_id`, `delivery_mode` (`aws_sns` | `local_simulated`), `status` (`sent` | `simulated` | `failed`), `sns_message_id`, `error_message`.

Use [`setup_aws.sh`](setup_aws.sh) to provision all three tables (on-demand billing `PAY_PER_REQUEST`) plus the SNS topic in one step.

---

## 8. IAM Role and Permission Requirements

Security principles strictly followed:
- **Zero hardcoded access keys or secret keys** in code, `.env`, or frontend files.
- **Boto3 default credential provider chain** automatically discovers the attached **EC2 IAM Instance Profile**.
- Least-privilege permissions scoped only to the three DynamoDB tables (plus `CandidateIdIndex` GSI) and `sns:Publish` on the `resume-analyzer-alerts` topic.

See [`iam-policy.json`](iam-policy.json) for the exact policy document. Replace `<AWS_REGION>` and `<ACCOUNT_ID>` with your own values, attach it to an IAM role (trust policy: `ec2.amazonaws.com`), and attach that role to your EC2 instance as an **Instance Profile**.

---

## 9. Amazon SNS Topic Configuration

1. Create an SNS Standard Topic named `resume-analyzer-alerts` (automated by `setup_aws.sh`).
2. Subscribe your hiring team email address:
   ```bash
   aws sns subscribe \
     --region us-east-1 \
     --topic-arn arn:aws:sns:us-east-1:<ACCOUNT_ID>:resume-analyzer-alerts \
     --protocol email \
     --notification-endpoint hiring-team@example.com
   ```
3. Confirm the subscription link sent to the inbox.
4. Set `SNS_TOPIC_ARN` in the EC2 environment.

### Events Published to SNS
- `high_match_alert` — Triggered when an analyzed resume meets or exceeds the configurable score threshold (default `78%`).
- `status_change` — Triggered when a candidate moves between pipeline stages (`New`, `Shortlisted`, `Interview`, `Offer`, `Rejected`).
- `bulk_status_change` — Triggered on bulk shortlist/interview/reject operations.
- `job_created` — Triggered when a new job description is published.
- `test_notification` — Triggered manually from `/notifications`.

---

## 10. Local Installation Instructions

### Windows (PowerShell)
```powershell
# Using Python 3.11+ or uv
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Linux / macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 11. Running the Application Locally

```powershell
# Runs in Local Demo Mode automatically when AWS resources are not configured
python app.py
```

Open **http://127.0.0.1:5000** in your browser.

On first startup, `instance/demo_data.json` is automatically populated with **4 job descriptions**, **12 realistic resumes scored live by the ranking engine**, and **4 simulated SNS alert events**. All edits, uploads, notes, and alerts persist across server restarts.

---

## 12. AWS EC2 Deployment Steps

1. **Provision DynamoDB tables & SNS topic** using `bash setup_aws.sh` from a workstation with admin AWS CLI access.
2. **Create IAM Role** for EC2 (`ec2.amazonaws.com` trust policy) and attach [`iam-policy.json`](iam-policy.json) with your region & account ID.
3. **Launch an EC2 instance** (Amazon Linux 2023 or Ubuntu 22.04 LTS, `t3.small` or `t3.micro`):
   - Attach the IAM Instance Profile.
   - Security Group inbound rules: port `22` (SSH from your IP) and port `80` / `5000` (HTTP).
4. **Install Python & project dependencies on EC2**:
   ```bash
   sudo dnf update -y && sudo dnf install -y python3 python3-pip git
   git clone <your-repo-url> resume-analyzer
   cd resume-analyzer
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
5. **Configure non-secret environment variables** (copy `.env.example` to `.env`):
   ```ini
   APP_MODE=aws
   AWS_REGION=us-east-1
   DYNAMODB_JOBS_TABLE=resume-analyzer-jobs
   DYNAMODB_CANDIDATES_TABLE=resume-analyzer-candidates
   DYNAMODB_NOTIFICATIONS_TABLE=resume-analyzer-notifications
   CANDIDATES_GSI_NAME=CandidateIdIndex
   SNS_TOPIC_ARN=arn:aws:sns:us-east-1:<ACCOUNT_ID>:resume-analyzer-alerts
   HIGH_MATCH_THRESHOLD=78
   SECRET_KEY=<generate-random-secret>
   ```
6. **Run with Gunicorn** (production WSGI server):
   ```bash
   source .venv/bin/activate
   gunicorn -w 2 -b 0.0.0.0:5000 app:app
   ```
   *(Optional: place Nginx on port 80 proxying to `127.0.0.1:5000`, and manage Gunicorn with a `systemd` unit.)*

---

## 13. Environment Variable Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_MODE` | `auto` | `demo` (local JSON), `aws` (strict DynamoDB+SNS), or `auto` (AWS if reachable, else demo) |
| `AWS_REGION` | `us-east-1` | Region for DynamoDB, SNS, and STS |
| `DYNAMODB_JOBS_TABLE` | `resume-analyzer-jobs` | DynamoDB table for job descriptions |
| `DYNAMODB_CANDIDATES_TABLE` | `resume-analyzer-candidates` | DynamoDB table for analyzed candidates |
| `DYNAMODB_NOTIFICATIONS_TABLE` | `resume-analyzer-notifications` | DynamoDB table for notification event logs |
| `CANDIDATES_GSI_NAME` | `CandidateIdIndex` | GSI on `candidate_id` for fast detail lookup |
| `SNS_TOPIC_ARN` | *(blank)* | Target Amazon SNS topic ARN (leave blank in demo mode) |
| `HIGH_MATCH_THRESHOLD` | `78` | Score threshold (0–100) for automatic high-match alerts |
| `FLASK_HOST` | `127.0.0.1` | Bind host for local Flask dev server |
| `FLASK_PORT` | `5000` | Port for local Flask dev server |
| `MAX_UPLOAD_MB` | `10` | Max upload size per multipart request |
| `SECRET_KEY` | dev fallback | Flask session secret (override in production) |

> **Never configure `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` inside the repository or `.env`.**

---

## 14. Testing Instructions

Verify the running server with:
- **Health check:** `GET http://127.0.0.1:5000/api/health`
- **AWS/Demo mode check:** `GET http://127.0.0.1:5000/api/aws/status`
- **Dashboard metrics:** `GET http://127.0.0.1:5000/api/dashboard`
- **Jobs CRUD:** Create, edit, and delete a role on `/jobs`.
- **Resume Analysis:** Upload a `.pdf`, `.docx`, or `.txt` file (or paste text using "Load Sample Resume") on `/analyze` and verify the explainable AI scorecard and high-match SNS alert log.
- **Filtering & Export:** Filter candidates by role, min score, status, or skill on `/candidates`, then click **Export CSV**.
- **Comparison:** Select 2–4 candidates and open `/compare`.
- **Persistence:** Restart `python app.py` and confirm created jobs, candidates, notes, and SNS logs remain intact in `instance/demo_data.json`.
