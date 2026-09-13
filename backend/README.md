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
