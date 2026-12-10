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

## Deploy to PythonAnywhere

The app uses only Python's standard library. No packages or virtualenv are
required.

1. In PythonAnywhere, create a **Manual Configuration** web app using Python
   3.13 (or another supported Python 3 version).
2. Commit and push the source changes and database-removal change first. Then,
   in a Bash console, clone the repository. Use a shallow clone so old Git
   history, which may contain the local database, is not copied:

   ```bash
   git clone --depth 1 <your-repository-url> ~/veterinarian-patient-manager
   mkdir -p ~/petemr-data
   ```

3. In the Web tab, set both **Source code** and **Working directory** to
   `/home/YOUR_USERNAME/veterinarian-patient-manager`.
4. Open the WSGI configuration file linked from the Web tab, replace its
   contents with the following, and replace `YOUR_USERNAME` with your
   PythonAnywhere username:

   ```python
   import os
   import sys

   project_path = "/home/YOUR_USERNAME/veterinarian-patient-manager"
   if project_path not in sys.path:
       sys.path.insert(0, project_path)

   os.environ["PETEMR_DB_PATH"] = "/home/YOUR_USERNAME/petemr-data/petemr.sqlite3"

   import server
   server.initialize_database()

   from wsgi import application
   ```

   This creates a new, empty database outside the source checkout, so deploys
   and Git updates do not overwrite it. It also keeps the local SQLite file
   out of the deployment.
5. Click **Reload** in the Web tab and open your PythonAnywhere site. Check the
   error log in the Web tab if the app does not load.

The app does not currently provide login or access control. Configure
PythonAnywhere access protection before entering real owner contact details or
patient records. The existing local database is intentionally not included in
the deployment; transfer data only through a private, secure method if needed.
Removing the database from the current Git tree does not erase it from older
commits. If the repository is public or shared, make it private and purge the
database from Git history before pushing these changes.
