# Mashrooi — Graduation Project Management System (GPMS)

**Mashrooi** is a Django-based Graduation Project Management System designed for university faculties (configured for Sana'a University, Faculty of Computer Science & IT) to manage the full lifecycle of graduation projects—from team formation and proposal review to AI-assisted quality checks, defense scheduling, and final grading.

---

## Key Features

- **Role-Based Operational Dashboards (`/dashboard/`)**: Tailored daily command centers for `Student`, `Supervisor`, `Committee Member`, `Coordinator`, and `Administrator` roles. Coordinator/Admin dashboards surface an exception-first Live Action Queue with clickable KPIs, 1-click actions (proposal approval, advisor assignment/reassignment, automated reminders), an advisor workload & capacity tracker, and a 7-day defense & milestone schedule.
- **Role-Based Accounts & Security**: Supports `Student`, `Supervisor`, `Committee Member`, `Coordinator`, and `Administrator` roles with email-based authentication, `@role_required` access enforcement across all pages and dashboards, staff invitation/activation links, password reset, temporary lockout after 3 failed login attempts, and an `AuditLog`.
- **Team Formation & Proposals**: Configurable `SubmissionWindow` deadlines, team creation/joining via unique `TM-XXXXXXXX` codes, proposal submission/resubmission, and coordinator/supervisor review workflows.
- **AI Plagiarism & Duplication Detection**: Compares proposals (title, domain, abstract, and extracted `.pdf`/`.docx` attachments) against historical proposals using multilingual Sentence-BERT (`paraphrase-multilingual-MiniLM-L12-v2`) and TF-IDF similarity, highlighting matching sentences.
- **AI Supervisor Matching**: Ranks eligible supervisors by semantic similarity to the proposal, academic degree, and remaining supervision capacity.
- **Milestones & Task Tracking**: Project milestones with weighted progress tracking, task assignments, and automated deadline reminders (`send_deadline_reminders`).
- **Document Versioning & Template Quality Evaluation**: Versioned document workspace with threaded feedback and automated `.docx` compliance scoring (`TemplateQualityEvaluator`) covering front matter, cross-reference lists (`List of Figures`, `List of Tables`, `List of Abbreviations`), Chapters 1–7, prototype-screen appendices, and references.
- **Conflict-Free Defense Scheduling & Interactive Rubric Grading**: Automated room, supervisor, and committee availability checks with alternative slot suggestions (`ConflictFreeDefenseScheduler`), plus an interactive rubric evaluation workspace with synchronized sliders, live total/standing preview, and project snapshot context.
- **Bilingual Interface**: Full English (`en`) and Arabic (`ar`) localization via Django i18n.

---

## Tech Stack

- **Backend**: Python, Django 6.1.2
- **Database**: PostgreSQL (`psycopg2-binary`)
- **AI / NLP**: `sentence-transformers`, `scikit-learn`, `numpy`, `joblib`
- **Document Parsing**: `python-docx`, `pypdf`
- **Frontend**: Django Templates, Bootstrap 5, custom CSS/JS (`mashrooi.css`, `headline-typing.js`, `tubes-bg.js`)

---

## Project Structure

```text
gradPro/
├── accounts/           # Custom User model, Department, AuditLog, auth & role decorators
├── ai_engine/          # Plagiarism check, supervisor matching, .docx quality check, defense scheduler
├── locale/             # Arabic (ar) translation files (.po / .mo)
├── mashrooi/           # Django project settings, root URLs, WSGI/ASGI
├── projects/           # Teams, proposals, projects, milestones, documents, defenses, analytics
├── static/             # Bootstrap 5 assets, custom CSS/JS, logos
├── templates/          # Base, landing, home, accounts/, and projects/ HTML templates
├── .env.example        # Environment variable template
├── manage.py
└── requirements.txt
```

---

## Getting Started

### 1. Prerequisites

- Python 3.12+
- PostgreSQL running locally (default database name in `mashrooi/settings.py`: `mashrooi` on `localhost:5432`)

### 2. Installation

```powershell
# Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt
```

### 3. Environment Configuration

Copy `.env.example` to `.env` and fill in your values:

```powershell
Copy-Item .env.example .env
```

| Variable | Description | Default / Example |
| --- | --- | --- |
| `DJANGO_DEBUG` | Enable debug mode | `True` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated allowed hosts | `localhost,127.0.0.1` |
| `MASHROOI_SITE_URL` | Public base URL for email links (leave empty locally) | `https://mashrooi.su.edu.ye` |
| `EMAIL_BACKEND` | Django email backend | `django.core.mail.backends.smtp.EmailBackend` |
| `EMAIL_HOST` | SMTP host | `smtp.gmail.com` |
| `EMAIL_PORT` | SMTP port | `587` |
| `EMAIL_USE_TLS` | Use TLS for SMTP | `True` |
| `EMAIL_HOST_USER` | SMTP username | — |
| `EMAIL_HOST_PASSWORD` | SMTP password / App Password | — |
| `DEFAULT_FROM_EMAIL` | Default sender address | — |

> **Note**: Database connection settings are currently defined in `mashrooi/settings.py` under `DATABASES['default']`. Ensure your local PostgreSQL instance has the `mashrooi` database created, or update `settings.py` for your environment.

### 4. Database Setup & Run

```powershell
# Apply migrations
python manage.py migrate

# Create an administrator account
python manage.py createsuperuser

# Run the development server
python manage.py runserver
```

---

## Testing & Management Commands

```powershell
# Run the test suite
python manage.py test

# Send in-app and email reminders for milestones due within 3 days
python manage.py send_deadline_reminders
```
