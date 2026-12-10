import io
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from datetime import date
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

import server
import wsgi


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        server.DATABASE = Path(self.temp.name) / "test.sqlite3"
        server.initialize_database()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.AppHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%s" % self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, path, method="GET", payload=None):
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def wsgi_request(self, path, method="GET", payload=None):
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        parsed = urlsplit(path)
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": parsed.path,
            "QUERY_STRING": parsed.query,
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": io.BytesIO(body),
        }
        response_data = {}

        def start_response(status, headers):
            response_data["status"] = int(status.split()[0])
            response_data["headers"] = dict(headers)

        response_body = b"".join(wsgi.application(environ, start_response))
        if response_data["headers"]["Content-Type"].startswith("application/json"):
            return response_data["status"], json.loads(response_body.decode("utf-8"))
        return response_data["status"], response_body

    def register_owner_and_pet(self):
        status, owner = self.request(
            "/api/clients",
            "POST",
            {"name": "Rina Putri", "phone": "08123456789"},
        )
        self.assertEqual(status, 201)
        status, pet = self.request(
            "/api/patients",
            "POST",
            {"client_id": owner["id"], "name": "Milo", "species": "Cat"},
        )
        self.assertEqual(status, 201)
        return owner, pet

    def test_owner_and_pet_are_linked_and_listed(self):
        owner, pet = self.register_owner_and_pet()
        status, owners = self.request("/api/clients")
        self.assertEqual(status, 200)
        self.assertEqual(owners[0]["id"], owner["id"])
        self.assertEqual(owners[0]["patient_count"], 1)
        status, patients = self.request("/api/patients")
        self.assertEqual(status, 200)
        self.assertEqual(patients[0]["id"], pet["id"])
        self.assertEqual(patients[0]["client_name"], "Rina Putri")

    def test_wsgi_application_serves_frontend_and_api(self):
        status, frontend = self.wsgi_request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Pet Clinic", frontend)

        status, owner = self.wsgi_request(
            "/api/clients",
            "POST",
            {"name": "Rina Putri", "phone": "08123456789"},
        )
        self.assertEqual(status, 201)
        status, pet = self.wsgi_request(
            "/api/patients",
            "POST",
            {"client_id": owner["id"], "name": "Milo", "species": "Cat"},
        )
        self.assertEqual(status, 201)
        day = date.today().isoformat()
        status, appointment = self.wsgi_request(
            "/api/appointments",
            "POST",
            {"patient_id": pet["id"], "date": day, "time": "10:30"},
        )
        self.assertEqual(status, 201)
        status, archived = self.wsgi_request(
            "/api/appointments/%s" % appointment["id"],
            "PATCH",
            {"status": "completed"},
        )
        self.assertEqual(status, 200)
        status, history = self.wsgi_request(
            "/api/appointments/archive?date=" + day
        )
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in history], [appointment["id"]])

    def test_daily_schedule_and_appointment_status(self):
        _, pet = self.register_owner_and_pet()
        day = date.today().isoformat()
        status, appointment = self.request(
            "/api/appointments",
            "POST",
            {"patient_id": pet["id"], "date": day, "time": "10:30", "reason": "Vaksin"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(appointment["patient_name"], "Milo")
        status, appointments = self.request("/api/appointments?date=" + day)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in appointments], [appointment["id"]])
        status, updated = self.request(
            "/api/appointments/%s" % appointment["id"],
            "PATCH",
            {"status": "completed"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "completed")

    def test_appointments_can_be_archived_searched_and_restored(self):
        _, pet = self.register_owner_and_pet()
        day = date.today().isoformat()
        status, appointment = self.request(
            "/api/appointments",
            "POST",
            {"patient_id": pet["id"], "date": day, "time": "10:30"},
        )
        self.assertEqual(status, 201)
        status, archived = self.request(
            "/api/appointments/%s" % appointment["id"],
            "PATCH",
            {"archived": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(archived["archived"])

        status, appointments = self.request("/api/appointments?date=" + day)
        self.assertEqual(status, 200)
        self.assertEqual(appointments, [])
        status, matches = self.request("/api/appointments/archive?q=Rina")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in matches], [appointment["id"]])
        status, matches = self.request("/api/appointments/archive?q=Milo")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in matches], [appointment["id"]])
        status, matches = self.request("/api/appointments/archive?q=unknown")
        self.assertEqual(status, 200)
        self.assertEqual(matches, [])
        status, matches = self.request("/api/appointments/archive?date=" + day)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in matches], [appointment["id"]])
        status, response = self.request("/api/appointments/archive?date=invalid")
        self.assertEqual(status, 400)
        self.assertIn("date", response["error"].lower())

        status, restored = self.request(
            "/api/appointments/%s" % appointment["id"],
            "PATCH",
            {"archived": False},
        )
        self.assertEqual(status, 200)
        self.assertFalse(restored["archived"])
        status, appointments = self.request("/api/appointments?date=" + day)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in appointments], [appointment["id"]])
        status, updated = self.request(
            "/api/appointments/%s" % appointment["id"],
            "PATCH",
            {"status": "completed"},
        )
        self.assertEqual(status, 200)
        status, appointments = self.request("/api/appointments?date=" + day)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in appointments], [appointment["id"]])
        status, history = self.request("/api/appointments/archive?date=" + day)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in history], [appointment["id"]])

    def test_existing_appointments_are_migrated_as_unarchived(self):
        legacy_database = Path(self.temp.name) / "legacy.sqlite3"
        server.DATABASE = legacy_database
        with closing(sqlite3.connect(legacy_database)) as db:
            with db:
                db.executescript(
                    """
                    CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL);
                    CREATE TABLE patients (
                        id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL,
                        name TEXT NOT NULL, species TEXT NOT NULL
                    );
                    CREATE TABLE appointments (
                        id INTEGER PRIMARY KEY, patient_id INTEGER NOT NULL,
                        scheduled_at TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'scheduled'
                    );
                    INSERT INTO clients (id, name, phone) VALUES (1, 'Rina Putri', '08123456789');
                    INSERT INTO patients (id, client_id, name, species) VALUES (1, 1, 'Milo', 'Cat');
                    INSERT INTO appointments (id, patient_id, scheduled_at)
                        VALUES (1, 1, '2026-12-10T10:30');
                    """
                )

        server.initialize_database()
        with closing(sqlite3.connect(legacy_database)) as db:
            archived = db.execute(
                "SELECT archived FROM appointments WHERE id = 1"
            ).fetchone()[0]
        self.assertEqual(archived, 0)

    def test_invalid_registration_and_schedule_date_are_rejected(self):
        status, response = self.request(
            "/api/clients", "POST", {"name": "", "phone": ""}
        )
        self.assertEqual(status, 400)
        self.assertIn("required", response["error"].lower())
        status, response = self.request("/api/appointments?date=invalid")
        self.assertEqual(status, 400)
        self.assertIn("date", response["error"].lower())

    def test_checkup_details_are_saved_and_returned_in_patient_history(self):
        _, pet = self.register_owner_and_pet()
        day = date.today().isoformat()
        status, appointment = self.request(
            "/api/appointments",
            "POST",
            {"patient_id": pet["id"], "date": day, "time": "10:30"},
        )
        self.assertEqual(status, 201)
        exam = {
            "vitals": {"weight": "4.2", "temperature": "38.5", "heart_rate": "120"},
            "systems": [
                {"normal": True, "findings": ""},
                {"normal": False, "findings": "Kotor pada telinga kanan"},
            ],
        }
        status, visit = self.request(
            "/api/visits",
            "POST",
            {
                "patient_id": pet["id"],
                "appointment_id": appointment["id"],
                "date": day,
                "anamnesis": "Garuk telinga sejak kemarin.",
                "diagnoses": ["Otitis", "Otitis"],
                "treatment": "Pembersihan telinga.",
                "exam": exam,
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(visit["diagnoses"], ["Otitis"])
        self.assertEqual(visit["exam"]["vitals"]["weight"], "4.2")
        self.assertEqual(visit["exam"]["systems"][1]["findings"], "Kotor pada telinga kanan")
        status, history = self.request("/api/patients/%s/visits" % pet["id"])
        self.assertEqual(status, 200)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["appointment_id"], appointment["id"])
        self.assertEqual(history[0]["anamnesis"], "Garuk telinga sejak kemarin.")

    def test_checkup_requires_anamnesis_or_diagnosis_and_valid_exam(self):
        _, pet = self.register_owner_and_pet()
        status, response = self.request(
            "/api/visits",
            "POST",
            {"patient_id": pet["id"], "date": date.today().isoformat()},
        )
        self.assertEqual(status, 400)
        self.assertIn("anamnesa", response["error"].lower())
        status, response = self.request(
            "/api/visits",
            "POST",
            {
                "patient_id": pet["id"],
                "date": date.today().isoformat(),
                "diagnoses": ["Sehat"],
                "exam": {"vitals": {"unexpected": "value"}, "systems": []},
            },
        )
        self.assertEqual(status, 400)
        self.assertIn("vital", response["error"].lower())


if __name__ == "__main__":
    unittest.main()
