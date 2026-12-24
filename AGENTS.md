# AGENTS.md

Guidance for AI coding agents working in the **Mashrooi** (Graduation Project Management System) repository.

## Project Overview

Mashrooi is a Django 6.1 web application (PostgreSQL backend) for managing university graduation projects end-to-end: user onboarding, team formation, proposal submission and review, AI-assisted plagiarism detection and supervisor matching, milestone/task tracking, document versioning with automated `.docx` template quality evaluation, rubric-based grading, conflict-free defense scheduling, and coordinator analytics.

## Repository Structure

- `mashrooi/` — Django project configuration (`settings.py`, `urls.py`, `wsgi.py`, `asgi.py`).
- `accounts/` — Custom authentication and user management (`User` with UUID PKs and email login, `Department`, `AuditLog`, role decorators, staff invitations, password reset).
- `projects/` — Core GPMS domain (`SubmissionWindow`, `Team`, `TeamMember`, `Proposal`, `ProposalAttachment`, `Project`, `Milestone`, `Task`, `Document`, `DocumentVersion`, `Feedback`, `DocumentQualityReport`, `PlagiarismReport`, `SupervisorSuggestion`, `SupervisorAssignment`, `EvaluationRubric`, `Evaluation`, `DefenseCommittee`, `Defense`, `Notification`, `BackgroundJob`), plus `dashboard_services.py`, `dashboard_views.py` (role-based operational dashboards & 1-click actions), `analytics_services.py`, `analytics_views.py`, `context_processors.py`, and management commands.
- `ai_engine/` — Python package (not listed in `INSTALLED_APPS`) providing:
  - `services.py` (`MashrooiAIEngine`): multilingual Sentence-BERT (`paraphrase-multilingual-MiniLM-L12-v2`) + TF-IDF plagiarism detection and supervisor matching, with embedding cache in `ai_cache/`.
  - `doc_quality.py` (`TemplateQualityEvaluator`): `.docx` structure and formatting compliance checks (front matter, cross-reference lists, Chapters 1–7, appendices/prototype screens, and references).
  - `scheduler.py` (`ConflictFreeDefenseScheduler`): room, supervisor, and committee conflict checks and alternative slot suggestions.
  - `extractors.py`: text extraction from uploaded `.pdf` and `.docx` files.
- `templates/` — Django HTML templates (`base.html`, `landing.html`, `home.html`, `accounts/`, `projects/`).
- `static/` — Vendored Bootstrap 5 CSS/JS, `css/mashrooi.css`, `js/headline-typing.js`, `js/tubes-bg.js`, and images.
- `locale/` — Bilingual localization files (`en` and `ar`, with `locale/ar/LC_MESSAGES/django.po` and `.mo`).

## Conventions & Guardrails

- **User Model & Auth**: `AUTH_USER_MODEL = "accounts.User"` (`USERNAME_FIELD = "email"`). Models use `UUIDField` primary keys. Always reference `settings.AUTH_USER_MODEL` in foreign keys.
- **Role-Based Access Control**: Protect all pages, operational dashboards, and analytics views with `@role_required(...)` from `accounts/decorators.py` (and `user_can_access_project` for project-scoped views). Roles are `STUDENT`, `SUPERVISOR`, `COMMITTEE`, `COORDINATOR`, `ADMIN`. Role-specific nav items are injected via `projects.context_processors.role_navigation` and rendered in `templates/base.html`.
- **URL Namespacing**: `accounts/urls.py` is un-namespaced; `projects/urls.py` uses `app_name = "projects"` (e.g., `projects:team_dashboard`).
- **Internationalization (AR/EN)**: Wrap Python user-facing strings with `gettext_lazy as _` (or `gettext`) and template strings with `{% trans %}` / `{% blocktrans %}`.
- **AI Engine**: Keep `MashrooiAIEngine.get_model()` as a lazy singleton so importing `ai_engine` does not eagerly load the transformer model during migrations or unrelated commands.
- **Secrets & Local Artifacts**: Never commit or echo `.env` values, database passwords, `SECRET_KEY`, `media/`, or `ai_cache/` artifacts. Use `.env` / environment variables for configuration.

## Common Commands

```powershell
# Run database migrations
python manage.py migrate

# Start development server
python manage.py runserver

# Run test suite (all apps or specific app)
python manage.py test
python manage.py test projects.tests_operational_dashboard projects.tests_routes
pytest ai_engine/tests.py -k TestBilingualDocQualityEvaluator

# Send milestone deadline reminders (due within 3 days)
python manage.py send_deadline_reminders

# Update / compile translation messages
python manage.py makemessages -l ar
python manage.py compilemessages
```

## Verification

- After modifying models, run `python manage.py makemigrations --check --dry-run` (or create migrations if schema changed).
- Run `python manage.py test accounts projects` after code changes and report exact results. Note that `ai_engine/tests.py` is currently minimal, and tests that invoke `MashrooiAIEngine` may require the Sentence-BERT model to be available or mocked.
