import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("PETEMR_DB_PATH", ROOT / "data" / "petemr.sqlite3"))
HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8000"))
STATUSES = {"scheduled", "completed", "cancelled"}


def connect():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def database():
    db = connect()
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize_database():
    with database() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS clients (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS patients (
                id INTEGER PRIMARY KEY,
                client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE RESTRICT,
                name TEXT NOT NULL,
                species TEXT NOT NULL,
                breed TEXT NOT NULL DEFAULT '',
                sex TEXT NOT NULL DEFAULT '',
                birth_date TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY,
                patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE RESTRICT,
                scheduled_at TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK (status IN ('scheduled', 'completed', 'cancelled')),
                archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS visits (
                id INTEGER PRIMARY KEY,
                patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE RESTRICT,
                appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
                visit_date TEXT NOT NULL,
                anamnesis TEXT NOT NULL DEFAULT '',
                diagnoses_json TEXT NOT NULL DEFAULT '[]',
                treatment TEXT NOT NULL DEFAULT '',
                exam_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_patients_client ON patients(client_id);
            CREATE INDEX IF NOT EXISTS idx_appointments_scheduled ON appointments(scheduled_at);
            CREATE INDEX IF NOT EXISTS idx_visits_patient_date ON visits(patient_id, visit_date DESC);
            """
        )
        appointment_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(appointments)")
        }
        if "archived" not in appointment_columns:
            db.execute(
                "ALTER TABLE appointments ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 "
                "CHECK (archived IN (0, 1))"
            )


def required_text(data, field, label):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required.")
    return value.strip()


def optional_text(data, field):
    value = data.get(field, "")
    if not isinstance(value, str):
        raise ValueError(f"Invalid value for {field}.")
    return value.strip()


def valid_date(value, label):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a valid date.")


class AppHandler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_000_000:
                raise ValueError("Invalid request body.")
            data = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Request body must be valid JSON.")
        if not isinstance(data, dict):
            raise ValueError("Isi permintaan harus berupa objek JSON.")
        return data

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.serve_frontend()
            return
        if not parsed.path.startswith("/api/"):
            self.send_error(404)
            return

        try:
            with database() as db:
                if parsed.path == "/api/clients":
                    rows = db.execute(
                        """
                        SELECT c.id, c.name, c.phone, c.email, c.address,
                               COUNT(p.id) AS patient_count
                        FROM clients c LEFT JOIN patients p ON p.client_id = c.id
                        GROUP BY c.id ORDER BY c.name COLLATE NOCASE
                        """
                    ).fetchall()
                    self.send_json(200, [dict(row) for row in rows])
                elif parsed.path == "/api/patients":
                    rows = db.execute(
                        """
                        SELECT p.id, p.client_id, p.name, p.species, p.breed,
                               p.sex, p.birth_date, p.notes,
                               c.name AS client_name, c.phone AS client_phone
                        FROM patients p JOIN clients c ON c.id = p.client_id
                        ORDER BY p.name COLLATE NOCASE
                        """
                    ).fetchall()
                    self.send_json(200, [dict(row) for row in rows])
                elif re.fullmatch(r"/api/patients/\d+/visits", parsed.path):
                    patient_id = int(parsed.path.split("/")[3])
                    if db.execute("SELECT 1 FROM patients WHERE id = ?", (patient_id,)).fetchone() is None:
                        self.send_json(404, {"error": "Patient not found."})
                        return
                    rows = db.execute(
                        """
                        SELECT id, patient_id, appointment_id, visit_date, anamnesis,
                               diagnoses_json, treatment, exam_json, created_at
                        FROM visits WHERE patient_id = ?
                        ORDER BY visit_date DESC, id DESC
                        """,
                        (patient_id,),
                    ).fetchall()
                    self.send_json(200, [self.visit_payload(row) for row in rows])
                elif parsed.path == "/api/appointments":
                    day = parse_qs(parsed.query).get("date", [""])[0]
                    day = valid_date(day, "Date")
                    rows = db.execute(
                        """
                        SELECT a.id, a.patient_id, a.scheduled_at, a.reason, a.status,
                               a.archived, p.name AS patient_name, p.species, p.breed,
                               c.name AS client_name, c.phone AS client_phone
                        FROM appointments a
                        JOIN patients p ON p.id = a.patient_id
                        JOIN clients c ON c.id = p.client_id
                        WHERE substr(a.scheduled_at, 1, 10) = ? AND a.archived = 0
                        ORDER BY a.scheduled_at, a.id
                        """,
                        (day,),
                    ).fetchall()
                    self.send_json(200, [dict(row) for row in rows])
                elif parsed.path == "/api/appointments/archive":
                    parameters = parse_qs(parsed.query)
                    query = parameters.get("q", [""])[0].strip()
                    day = parameters.get("date", [""])[0].strip()
                    if day:
                        day = valid_date(day, "Date")
                    rows = db.execute(
                        """
                        SELECT a.id, a.patient_id, a.scheduled_at, a.reason, a.status,
                               a.archived, p.name AS patient_name, p.species, p.breed,
                               c.name AS client_name, c.phone AS client_phone
                        FROM appointments a
                        JOIN patients p ON p.id = a.patient_id
                        JOIN clients c ON c.id = p.client_id
                        WHERE (a.archived = 1 OR a.status = 'completed')
                          AND (? = '' OR substr(a.scheduled_at, 1, 10) = ?)
                          AND (instr(lower(p.name), lower(?)) > 0
                               OR instr(lower(c.name), lower(?)) > 0)
                        ORDER BY a.scheduled_at DESC, a.id DESC
                        """,
                        (day, day, query, query),
                    ).fetchall()
                    self.send_json(200, [dict(row) for row in rows])
                else:
                    self.send_json(404, {"error": "Route not found."})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except sqlite3.Error:
            self.send_json(500, {"error": "Data gagal dibaca dari database."})

    def do_POST(self):
        try:
            data = self.read_json()
            with database() as db:
                if self.path == "/api/clients":
                    client_id = self.insert_client(db, data)
                    row = db.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
                    self.send_json(201, dict(row))
                elif self.path == "/api/patients":
                    patient_id = self.insert_patient(db, data)
                    row = db.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
                    self.send_json(201, dict(row))
                elif self.path == "/api/visits":
                    visit_id = self.insert_visit(db, data)
                    row = db.execute(
                        """
                        SELECT id, patient_id, appointment_id, visit_date, anamnesis,
                               diagnoses_json, treatment, exam_json, created_at
                        FROM visits WHERE id = ?
                        """,
                        (visit_id,),
                    ).fetchone()
                    self.send_json(201, self.visit_payload(row))
                elif self.path == "/api/appointments":
                    patient_id = data.get("patient_id")
                    if not isinstance(patient_id, int) or isinstance(patient_id, bool):
                        raise ValueError("Choose a valid patient.")
                    day = valid_date(data.get("date"), "Date")
                    time = required_text(data, "time", "Time")
                    try:
                        datetime.strptime(time, "%H:%M")
                    except ValueError:
                        raise ValueError("Time must use a valid time format.")
                    if db.execute("SELECT 1 FROM patients WHERE id = ?", (patient_id,)).fetchone() is None:
                        self.send_json(404, {"error": "Patient not found."})
                        return
                    cursor = db.execute(
                        """
                        INSERT INTO appointments (patient_id, scheduled_at, reason)
                        VALUES (?, ?, ?)
                        """,
                        (patient_id, f"{day}T{time}", optional_text(data, "reason")),
                    )
                    row = db.execute(
                        """
                        SELECT a.id, a.patient_id, a.scheduled_at, a.reason, a.status,
                               p.name AS patient_name, p.species, p.breed,
                               c.name AS client_name, c.phone AS client_phone
                        FROM appointments a JOIN patients p ON p.id = a.patient_id
                        JOIN clients c ON c.id = p.client_id WHERE a.id = ?
                        """,
                        (cursor.lastrowid,),
                    ).fetchone()
                    self.send_json(201, dict(row))
                else:
                    self.send_json(404, {"error": "Route not found."})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except sqlite3.IntegrityError:
            self.send_json(400, {"error": "Related data is invalid."})
        except sqlite3.Error:
            self.send_json(500, {"error": "Data gagal disimpan ke database."})

    def do_PATCH(self):
        match = re.fullmatch(r"/api/appointments/(\d+)", urlparse(self.path).path)
        if not match:
            self.send_json(404, {"error": "Route not found."})
            return
        try:
            data = self.read_json()
            if len(data) != 1:
                raise ValueError("Provide either an appointment status or archive state.")
            appointment_id = int(match.group(1))
            with database() as db:
                if "status" in data:
                    status = required_text(data, "status", "Status")
                    if status not in STATUSES:
                        raise ValueError("Invalid appointment status.")
                    cursor = db.execute(
                        "UPDATE appointments SET status = ? WHERE id = ?",
                        (status, appointment_id),
                    )
                    response = {"id": appointment_id, "status": status}
                elif "archived" in data:
                    archived = data["archived"]
                    if not isinstance(archived, bool):
                        raise ValueError("Archive state must be true or false.")
                    cursor = db.execute(
                        "UPDATE appointments SET archived = ? WHERE id = ?",
                        (int(archived), appointment_id),
                    )
                    response = {"id": appointment_id, "archived": archived}
                else:
                    raise ValueError("Provide an appointment status or archive state.")
                if cursor.rowcount == 0:
                    self.send_json(404, {"error": "Appointment not found."})
                    return
                self.send_json(200, response)
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except sqlite3.Error:
            self.send_json(500, {"error": "Status janji temu gagal diperbarui."})

    def insert_client(self, db, data):
        cursor = db.execute(
            "INSERT INTO clients (name, phone, email, address) VALUES (?, ?, ?, ?)",
            (
                required_text(data, "name", "Owner name"),
                required_text(data, "phone", "Phone number"),
                optional_text(data, "email"),
                optional_text(data, "address"),
            ),
        )
        return cursor.lastrowid

    def insert_patient(self, db, data):
        client_id = data.get("client_id")
        if not isinstance(client_id, int) or isinstance(client_id, bool):
            raise ValueError("Choose a valid owner.")
        birth_date = optional_text(data, "birth_date")
        if birth_date:
            birth_date = valid_date(birth_date, "Birth date")
        species = required_text(data, "species", "Species")
        if species not in {"Cat", "Dog", "Rabbit", "Bird"}:
            raise ValueError("Species must be Cat, Dog, Rabbit, or Bird.")
        cursor = db.execute(
            """
            INSERT INTO patients (client_id, name, species, breed, sex, birth_date, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                client_id,
                required_text(data, "name", "Patient name"),
                species,
                optional_text(data, "breed"),
                optional_text(data, "sex"),
                birth_date,
                optional_text(data, "notes"),
            ),
        )
        return cursor.lastrowid

    def insert_visit(self, db, data):
        patient_id = data.get("patient_id")
        if not isinstance(patient_id, int) or isinstance(patient_id, bool):
            raise ValueError("Choose a valid patient.")
        if db.execute("SELECT 1 FROM patients WHERE id = ?", (patient_id,)).fetchone() is None:
            raise ValueError("Patient not found.")

        appointment_id = data.get("appointment_id")
        if appointment_id is not None:
            if not isinstance(appointment_id, int) or isinstance(appointment_id, bool):
                raise ValueError("Invalid appointment.")
            appointment = db.execute(
                "SELECT patient_id FROM appointments WHERE id = ?", (appointment_id,)
            ).fetchone()
            if appointment is None or appointment["patient_id"] != patient_id:
                raise ValueError("Appointment is not associated with this patient.")
        visit_date = valid_date(data.get("date"), "Visit date")
        anamnesis = optional_text(data, "anamnesis")
        diagnoses = data.get("diagnoses", [])
        if not isinstance(diagnoses, list) or any(not isinstance(item, str) for item in diagnoses):
            raise ValueError("Diagnosis must be a list of text.")
        diagnoses = list(dict.fromkeys(item.strip() for item in diagnoses if item.strip()))
        if not anamnesis and not diagnoses:
            raise ValueError("Isi anamnesa atau tambahkan diagnosa terlebih dahulu.")

        exam = data.get("exam", {})
        if not isinstance(exam, dict):
            raise ValueError("Detailed exam is invalid.")
        vitals = exam.get("vitals", {})
        systems = exam.get("systems", [])
        if not isinstance(vitals, dict) or not isinstance(systems, list):
            raise ValueError("Detailed exam data is invalid.")
        allowed_vitals = {"weight", "temperature", "heart_rate", "respiratory_rate", "crt", "mucous_membranes"}
        if any(key not in allowed_vitals or not isinstance(value, str) for key, value in vitals.items()):
            raise ValueError("Vital sign value is invalid.")
        if len(systems) > 12 or any(
            not isinstance(item, dict)
            or not isinstance(item.get("normal", False), bool)
            or not isinstance(item.get("findings", ""), str)
            for item in systems
        ):
            raise ValueError("Body system findings are invalid.")
        normalized_exam = {
            "vitals": {key: value.strip() for key, value in vitals.items()},
            "systems": [
                {"normal": item.get("normal", False), "findings": item.get("findings", "").strip()}
                for item in systems
            ],
        }
        cursor = db.execute(
            """
            INSERT INTO visits (
                patient_id, appointment_id, visit_date, anamnesis,
                diagnoses_json, treatment, exam_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                patient_id,
                appointment_id,
                visit_date,
                anamnesis,
                json.dumps(diagnoses, ensure_ascii=False),
                optional_text(data, "treatment"),
                json.dumps(normalized_exam, ensure_ascii=False),
            ),
        )
        return cursor.lastrowid

    @staticmethod
    def visit_payload(row):
        payload = dict(row)
        payload["diagnoses"] = json.loads(payload.pop("diagnoses_json"))
        payload["exam"] = json.loads(payload.pop("exam_json"))
        return payload

    def serve_frontend(self):
        try:
            body = (ROOT / "index.html").read_bytes()
        except OSError:
            self.send_error(500, "Frontend index.html was not found.")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args))


if __name__ == "__main__":
    initialize_database()
    print(f"NarooPet berjalan di http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), AppHandler).serve_forever()
