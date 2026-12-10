# NarooPet EMR

Lightweight clinic scheduling and registration app using Python's standard
library and SQLite. Owners are stored as clients; pets are stored as patients
and linked to their owner.

## Run locally

Requires Python 3.8 or newer; no packages need to be installed.

```powershell
python server.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The SQLite database is
created automatically at `data\petemr.sqlite3` on first launch. Set the
`PETEMR_DB_PATH` environment variable to use a different database file.

The app supports day-by-day appointment scheduling, appointment completion or
cancellation, owner registration, registration of multiple pets per owner,
and patient medical records with anamnesis, diagnoses, treatment, vital signs,
body-system findings, and visit history.
