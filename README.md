# NarooPet EMR

Lightweight clinic scheduling and registration app. It supports client and
patient registration, appointments, and patient visit records.

## Run locally

Requires Python 3.8 or newer.

```powershell
pip install -r requirements.txt
$env:APP_USERNAME = "clinic-admin"
$env:APP_PASSWORD = "choose-a-long-unique-password"
$env:SESSION_SECRET = (& python -c "import secrets; print(secrets.token_urlsafe(48))")
python server.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and sign in with the
configured username and password. By default, local development uses SQLite
at `data\petemr.sqlite3`. Set `PETEMR_DB_PATH` to use another file.

When `DATABASE_URL` is set, the app uses PostgreSQL and creates its tables on
startup. Keep database credentials, `APP_PASSWORD`, and `SESSION_SECRET` out of
source control.

## Deploy on Render

The included [render.yaml](render.yaml) configures the Python web service.
Deployment requires a Render web-service plan and a managed PostgreSQL
database; check Render's current pricing and backup options before creating
resources.

1. Push this repository to GitHub.
2. Create a managed PostgreSQL database in Render, preferably in a region close
   to the clinic. Copy its **Internal Database URL**.
3. In Render, create a Blueprint from the GitHub repository. When prompted for
   `DATABASE_URL`, provide the database URL. If it is not prompted, add it to
   the web service's environment variables.
4. Deploy the service. The Blueprint generates `APP_PASSWORD` and
   `SESSION_SECRET`; find the generated `APP_PASSWORD` in the service's
   environment settings. Sign in as `clinic-admin`.
5. Open the deployed service URL and confirm the login and health check work.

The service listens on Render's `PORT`, binds to all network interfaces, and
uses `/healthz` for its health check.

### Move existing local data

The app does not import the local SQLite database automatically. Back it up
first, create the PostgreSQL database, then run the migration from a trusted
computer with its external database URL:

```powershell
$env:DATABASE_URL = "your-postgres-connection-url"
python migrate_sqlite_to_postgres.py
```

The migration stops if any target table already contains rows and leaves the
SQLite source unchanged. Verify the migrated records before using the hosted
app, then configure the Render service with the database's Internal Database
URL. Do not commit the connection URL or share it.

## Security notes

The sign-in is a single shared clinic account, not individual staff accounts.
Sessions use an HTTP-only, same-site cookie and expire after 12 hours. Use
HTTPS, a unique strong password, a private database, and verified backups.
This prototype does not provide per-user permissions, audit logs, or
compliance certification; assess those requirements before storing real
medical or client data.
