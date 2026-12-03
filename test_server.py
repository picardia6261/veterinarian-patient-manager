import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from http.server import ThreadingHTTPServer

import server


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
            {"client_id": owner["id"], "name": "Milo", "species": "Kucing"},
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

    def test_invalid_registration_and_schedule_date_are_rejected(self):
        status, response = self.request(
            "/api/clients", "POST", {"name": "", "phone": ""}
        )
        self.assertEqual(status, 400)
        self.assertIn("wajib", response["error"])
        status, response = self.request("/api/appointments?date=invalid")
        self.assertEqual(status, 400)
        self.assertIn("tanggal", response["error"].lower())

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
