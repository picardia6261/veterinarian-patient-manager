import json
import re
import sqlite3
from datetime import datetime
from http import HTTPStatus
from urllib.parse import parse_qs

import server


def _response(start_response, status, payload, content_type="application/json; charset=utf-8", extra_headers=None):
    body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [body]


def _read_json(environ):
    try:
        length = int(environ.get("CONTENT_LENGTH") or "0")
        if length <= 0 or length > 1_000_000:
            raise ValueError("Invalid request body.")
        data = json.loads(environ["wsgi.input"].read(length))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("Request body must be valid JSON.")
    if not isinstance(data, dict):
        raise ValueError("Request body must be a JSON object.")
    return data


def _get(path, query_string, db):
    parameters = parse_qs(query_string)
    if path == "/api/clients":
        rows = db.execute(
            """
            SELECT c.id, c.name, c.phone, c.email, c.address,
                   COUNT(p.id) AS patient_count
            FROM clients c LEFT JOIN patients p ON p.client_id = c.id
            GROUP BY c.id ORDER BY c.name COLLATE NOCASE
            """
        ).fetchall()
        return [dict(row) for row in rows]
    if path == "/api/patients":
        rows = db.execute(
            """
            SELECT p.id, p.client_id, p.name, p.species, p.breed,
                   p.sex, p.birth_date, p.notes,
                   c.name AS client_name, c.phone AS client_phone
            FROM patients p JOIN clients c ON c.id = p.client_id
            ORDER BY p.name COLLATE NOCASE
            """
        ).fetchall()
        return [dict(row) for row in rows]
    if re.fullmatch(r"/api/patients/\d+/visits", path):
        patient_id = int(path.split("/")[3])
        if db.execute("SELECT 1 FROM patients WHERE id = ?", (patient_id,)).fetchone() is None:
            raise LookupError("Patient not found.")
        rows = db.execute(
            """
            SELECT id, patient_id, appointment_id, visit_date, anamnesis,
                   diagnoses_json, treatment, exam_json, created_at
            FROM visits WHERE patient_id = ?
            ORDER BY visit_date DESC, id DESC
            """,
            (patient_id,),
        ).fetchall()
        return [server.AppHandler.visit_payload(row) for row in rows]
    if path == "/api/appointments":
        day = server.valid_date(parameters.get("date", [""])[0], "Date")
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
        return [dict(row) for row in rows]
    if path == "/api/appointments/archive":
        query = parameters.get("q", [""])[0].strip()
        day = parameters.get("date", [""])[0].strip()
        if day:
            day = server.valid_date(day, "Date")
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
        return [dict(row) for row in rows]
    raise LookupError("Route not found.")


def _post(path, data, db):
    if path == "/api/clients":
        client_id = server.AppHandler.insert_client(None, db, data)
        row = db.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
        return 201, dict(row)
    if path == "/api/patients":
        patient_id = server.AppHandler.insert_patient(None, db, data)
        row = db.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        return 201, dict(row)
    if path == "/api/visits":
        visit_id = server.AppHandler.insert_visit(None, db, data)
        row = db.execute(
            """
            SELECT id, patient_id, appointment_id, visit_date, anamnesis,
                   diagnoses_json, treatment, exam_json, created_at
            FROM visits WHERE id = ?
            """,
            (visit_id,),
        ).fetchone()
        return 201, server.AppHandler.visit_payload(row)
    if path == "/api/appointments":
        patient_id = data.get("patient_id")
        if not isinstance(patient_id, int) or isinstance(patient_id, bool):
            raise ValueError("Choose a valid patient.")
        day = server.valid_date(data.get("date"), "Date")
        time = server.required_text(data, "time", "Time")
        try:
            datetime.strptime(time, "%H:%M")
        except ValueError:
            raise ValueError("Time must use a valid time format.")
        if db.execute("SELECT 1 FROM patients WHERE id = ?", (patient_id,)).fetchone() is None:
            raise LookupError("Patient not found.")
        cursor = db.execute(
            "INSERT INTO appointments (patient_id, scheduled_at, reason) VALUES (?, ?, ?)",
            (patient_id, f"{day}T{time}", server.optional_text(data, "reason")),
        )
        row = db.execute(
            """
            SELECT a.id, a.patient_id, a.scheduled_at, a.reason, a.status,
                   p.name AS patient_name, p.species, p.breed,
                   c.name AS client_name, c.phone AS client_phone
            FROM appointments a
            JOIN patients p ON p.id = a.patient_id
            JOIN clients c ON c.id = p.client_id
            WHERE a.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
        return 201, dict(row)
    raise LookupError("Route not found.")


def _patch(path, data, db):
    match = re.fullmatch(r"/api/appointments/(\d+)", path)
    if not match:
        raise LookupError("Route not found.")
    if len(data) != 1:
        raise ValueError("Provide either an appointment status or archive state.")
    appointment_id = int(match.group(1))
    if "status" in data:
        status = server.required_text(data, "status", "Status")
        if status not in server.STATUSES:
            raise ValueError("Invalid appointment status.")
        cursor = db.execute(
            "UPDATE appointments SET status = ? WHERE id = ?", (status, appointment_id)
        )
        result = {"id": appointment_id, "status": status}
    elif "archived" in data:
        archived = data["archived"]
        if not isinstance(archived, bool):
            raise ValueError("Archive state must be true or false.")
        cursor = db.execute(
            "UPDATE appointments SET archived = ? WHERE id = ?",
            (int(archived), appointment_id),
        )
        result = {"id": appointment_id, "archived": archived}
    else:
        raise ValueError("Provide an appointment status or archive state.")
    if cursor.rowcount == 0:
        raise LookupError("Appointment not found.")
    return result


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/")
    query_string = environ.get("QUERY_STRING", "")

    if method == "GET" and path == "/":
        try:
            body = (server.ROOT / "index.html").read_bytes()
        except OSError:
            return _response(start_response, 500, b"Frontend index.html was not found.", "text/plain; charset=utf-8")
        return _response(start_response, 200, body, "text/html; charset=utf-8")

    if not path.startswith("/api/"):
        return _response(start_response, 404, {"error": "Route not found."})
    if method not in {"GET", "POST", "PATCH"}:
        return _response(start_response, 405, {"error": "Method not allowed."}, extra_headers=[("Allow", "GET, POST, PATCH")])

    try:
        data = _read_json(environ) if method in {"POST", "PATCH"} else None
        with server.database() as db:
            if method == "GET":
                result = _get(path, query_string, db)
                status = 200
            elif method == "POST":
                status, result = _post(path, data, db)
            else:
                result = _patch(path, data, db)
                status = 200
        return _response(start_response, status, result)
    except ValueError as exc:
        return _response(start_response, 400, {"error": str(exc)})
    except LookupError as exc:
        return _response(start_response, 404, {"error": str(exc)})
    except sqlite3.IntegrityError:
        return _response(start_response, 400, {"error": "Related data is invalid."})
    except sqlite3.Error:
        return _response(start_response, 500, {"error": "Database request failed."})
