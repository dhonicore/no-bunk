# NoBunk V2 Backend

## Setup

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your values
uvicorn app.main:app --reload
```

## Migrations (Supabase SQL Editor)

Apply in order, once, on a fresh project:

1. `001_initial_schema.sql`
2. `002_dev_seed.sql`, `003_timetable_seed.sql` (dev only)
3. `004_rls_policies.sql` (dev only — **never on production**)
4. `005_rls_production.sql`
5. `006_baseline_as_of_date.sql`, `007_cancel_subject_override.sql`, `008_baseline_as_of_review.sql`
6. `009_shared_tables_read_only.sql` — shared config tables must stay SELECT-only for the public key
7. `010_record_session_count.sql` — required before the API writes `attendance_records.session_count`

`009` is safe to re-run and must be re-run if `004` is ever applied to a project.

## Structure

```
app/
├── main.py              # FastAPI app factory
├── core/
│   ├── config.py        # Settings via pydantic-settings
│   └── database.py      # Supabase client
├── models/              # Pydantic schemas (request/response)
│   ├── user.py
│   ├── subject.py
│   ├── attendance.py
│   └── timetable.py
├── routes/              # API route modules
│   ├── users.py
│   ├── subjects.py
│   ├── attendance.py
│   └── dashboard.py
└── services/            # Business logic (deterministic calculations)
    └── attendance.py
```
