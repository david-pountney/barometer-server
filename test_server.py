from contextlib import closing
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import barometer_monitor as monitor
import server


class BarometerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for module, name, value in [
            (server, "DATABASE", root / "barometer.db"),
            (server, "NTFY_TOPIC", ""),
            (monitor, "BASE", root),
        ]:
            change = patch.object(module, name, value)
            change.start()
            self.addCleanup(change.stop)
        server.create_database()
        self.client = server.app.test_client()

    def send(self):
        return self.client.post("/reading", json={"pressure": 1012.4, "temperature": 21})

    def test_first_run(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/readings").json, [])
        self.assertEqual(self.send().json, {"status": "saved"})
        server.create_database()
        self.assertEqual(self.client.get("/readings?hours=1").json[0]["pressure"], 1012.4)
        self.assertEqual(self.client.post("/migraine").status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_bad_inputs(self):
        for data in [{}, [1], {"pressure": "nan", "temperature": 21}]:
            self.assertEqual(self.client.post("/reading", json=data).status_code, 400)
        self.assertEqual(self.client.get("/readings?hours=-1").status_code, 400)

    @patch.object(monitor, "notify")
    def test_outage_and_recovery(self, notify):
        monitor.check()
        monitor.check()
        self.assertEqual(notify.call_count, 1)
        self.send()
        monitor.check()
        self.assertEqual(notify.call_count, 2)

    @patch.object(server, "send_pressure_notification", return_value=True)
    def test_alert_cooldown(self, notify):
        old = datetime.now(timezone.utc) - timedelta(hours=3, minutes=1)
        with closing(sqlite3.connect(server.DATABASE)) as db, db:
            db.execute("INSERT INTO readings(timestamp,pressure,temperature) VALUES (?,1008,20)",
                       (old.isoformat(),))
        self.send()
        self.send()
        notify.assert_called_once()
