"""Scheduling and public next-match summaries on isolated PostgreSQL."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import psycopg

import test_g16 as fixtures
from joinforce.matches import queries
from joinforce.matches.services import save_schedule


class ScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.DecisionTests.setUpClass()
        cls.fixture = fixtures.DecisionTests()

    @classmethod
    def tearDownClass(cls):
        fixtures.DecisionTests.tearDownClass()

    def setUp(self):
        self.t = self.fixture
        self.t.setUp()
        for registration_id in range(1, 9):
            self.assertEqual(self.t.decide(registration_id).status_code, 303)
        self.assertEqual(self.t.post(self.t.organizer, "/matches/tournaments/1/bracket").status_code, 303)
        self.first = self.t.conn.execute("SELECT match_id FROM match_details WHERE round_no=1 ORDER BY slot_no").fetchall()
        self.match_id = self.first[0]["match_id"]
        self.path = f"/matches/{self.match_id}/schedule"

    def save(self, value, client=None, **values):
        return self.t.post(client or self.t.organizer, self.path, scheduled_at=value, **values)

    def stored(self):
        return self.t.conn.execute("SELECT scheduled_at FROM match_details WHERE match_id=%s", (self.match_id,)).fetchone()["scheduled_at"]

    def test_save_edit_and_clear_visible_to_independent_visitor(self):
        visitor = self.t.app.test_client()
        self.assertIn("Saat henüz belirlenmedi", visitor.get("/tournaments/1").get_data(as_text=True))
        self.assertEqual(self.save("2099-01-02T20:30").status_code, 303)
        self.assertEqual(self.stored().isoformat(), "2099-01-02T17:30:00+00:00")
        for path in ["/tournaments/1", "/matches/tournaments/1/schedule", "/matches/tournaments/1/bracket"]:
            html = visitor.get(path).get_data(as_text=True)
            self.assertIn("02.01.2099 20:30", html)
            self.assertTrue("Türkiye saati" in html or "Europe/Istanbul" in html)
        form = self.t.organizer.get(self.path).get_data(as_text=True)
        self.assertIn('value="2099-01-02T20:30"', form)
        self.assertEqual(self.save("2099-01-03T21:15").status_code, 303)
        html = visitor.get("/tournaments/1").get_data(as_text=True)
        self.assertIn("03.01.2099 21:15", html)
        self.assertNotIn("02.01.2099 20:30", html)
        self.assertEqual(self.save("").status_code, 303)
        self.assertIsNone(self.stored())

    def test_invalid_dates_preserve_previous_schedule(self):
        self.save("2099-01-02T20:30")
        before = self.stored()
        for value in ["2026-02-30T12:00", "2026-13-01T12:00", "2026-01-01T24:00",
                      "202026-01-01T12:00", "0000-01-01T12:00", "0001-01-01T00:00", "2026-01-01",
                      "2026-01-01T12:00Z", "2026-01-01T12:00\0", "bad"]:
            with self.subTest(value=value):
                self.assertEqual(self.save(value).status_code, 400)
                self.assertEqual(self.stored(), before)

    def test_schedule_cannot_precede_tournament_start(self):
        # UTC 17:00 is Istanbul 20:00; compare instants, not the form's clock text.
        self.t.conn.execute("UPDATE tournaments SET start_at='2099-01-02 17:00+00' WHERE tournament_id=1")
        self.assertEqual(self.save("2099-01-02T19:59").status_code, 400)
        self.assertIsNone(self.stored())
        self.assertEqual(self.save("2099-01-02T20:00").status_code, 303)
        before = self.stored()
        response = self.save("2099-01-01T23:59")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Maç saati turnuvanın başlangıcından önce olamaz", response.get_data(as_text=True))
        self.assertEqual(self.stored(), before)
        html = self.t.organizer.get(self.path).get_data(as_text=True)
        self.assertIn('min="2099-01-02T20:00"', html)
        self.assertEqual(self.save("2099-01-02T20:01").status_code, 303)
        self.assertEqual(self.save("").status_code, 303)
        self.assertIsNone(self.stored())

    def test_authorization_csrf_and_draft_privacy(self):
        other = self.t.login(self.t.add_user("schedule-other", "organizer"))
        captain = self.t.login(self.t.players[0][0])
        for client in [other, captain, self.t.admin]:
            self.assertEqual(client.get(self.path).status_code, 403)
            self.assertEqual(self.save("2099-01-02T20:30", client).status_code, 403)
        self.assertEqual(self.t.app.test_client().get(self.path).status_code, 302)
        self.assertEqual(self.save("2099-01-02T20:30", csrf_token="bad").status_code, 400)
        self.assertIsNone(self.stored())
        html = self.t.app.test_client().get("/matches/tournaments/1/schedule").get_data(as_text=True)
        self.assertNotIn("Saat belirle", html)
        self.assertIn("Saat belirle", self.t.organizer.get("/matches/tournaments/1/schedule").get_data(as_text=True))
        self.t.conn.execute("UPDATE tournaments SET status='draft' WHERE tournament_id=1")
        self.assertEqual(self.t.app.test_client().get("/matches/tournaments/1/schedule").status_code, 404)
        self.assertEqual(other.get("/matches/tournaments/1/schedule").status_code, 404)
        self.assertEqual(self.t.organizer.get("/matches/2147483648/schedule").status_code, 404)

    def test_started_completed_and_closed_tournaments_reject_stale_forms(self):
        self.save("2099-01-02T20:30")
        before = self.stored()
        for status in ["in_progress", "completed"]:
            self.t.conn.execute("UPDATE matches SET status=%s WHERE match_id=%s", (status, self.match_id))
            self.assertEqual(self.save("2099-01-03T21:15").status_code, 400)
            self.assertEqual(self.stored(), before)
        self.t.conn.execute("UPDATE matches SET status='pending' WHERE match_id=%s", (self.match_id,))
        self.t.conn.execute("UPDATE tournaments SET status='ongoing' WHERE tournament_id=1")
        self.assertEqual(self.save("2099-01-03T21:15").status_code, 303)
        before = self.stored()
        for status in ["open", "completed", "cancelled"]:
            self.t.conn.execute("UPDATE tournaments SET status=%s WHERE tournament_id=1", (status,))
            self.assertEqual(self.save("").status_code, 400)
            self.assertEqual(self.stored(), before)

    def test_next_match_uses_earliest_ready_pending_match(self):
        later = self.first[1]["match_id"]
        self.t.conn.execute("UPDATE matches SET scheduled_at='2099-01-04 20:00+03' WHERE match_id=%s", (self.match_id,))
        self.t.conn.execute("UPDATE matches SET scheduled_at='2099-01-03 20:00+03' WHERE match_id=%s", (later,))
        # Unknown future opponents must not become the next match even with an earlier time.
        self.t.conn.execute("UPDATE matches SET scheduled_at='2099-01-02 10:00+03' WHERE round_no=2")
        def card():
            html = self.t.app.test_client().get("/tournaments/1").get_data(as_text=True)
            return html.split('aria-label="Sıradaki maç"')[1].split("</section>")[0]
        self.assertIn("Takım 3", card())
        self.assertIn("03.01.2099 20:00", card())
        self.assertIn("Çeyrek final", card())
        self.t.conn.execute("UPDATE matches SET status='in_progress' WHERE match_id=%s", (later,))
        self.assertIn("Takım 1", card())
        self.t.conn.execute("UPDATE matches SET scheduled_at=NULL WHERE round_no=1")
        self.assertIn("Saat henüz belirlenmedi", card())

    def test_schedule_update_rolls_back_and_deleted_match_refuses_stale_save(self):
        self.save("2099-01-02T20:30")
        before = self.stored()
        original = queries.update_schedule
        def fail(conn, match_id, value):
            original(conn, match_id, value)
            conn.execute("SELECT 1 / 0")
        with patch.object(queries, "update_schedule", side_effect=fail):
            with self.assertRaises(psycopg.errors.DivisionByZero):
                self.save("2099-01-03T21:15")
        self.assertEqual(self.stored(), before)
        read, proceed = Event(), Event()
        original_find = queries.find_match
        def paused(match_id):
            row = original_find(match_id)
            read.set()
            if not proceed.wait(5):
                raise TimeoutError
            return row
        def save_stale():
            with self.t.app.app_context():
                try:
                    save_schedule(2, self.match_id, "2099-01-03T21:15")
                except LookupError:
                    return "missing"
        with patch.object(queries, "find_match", side_effect=paused), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(save_stale)
            try:
                self.assertTrue(read.wait(5))
                self.assertEqual(self.t.post(self.t.organizer, "/matches/tournaments/1/bracket/reset", confirm="yes").status_code, 303)
            finally:
                proceed.set()
            self.assertEqual(future.result(timeout=10), "missing")
        self.assertEqual(self.t.conn.execute("SELECT count(*) AS n FROM match_details").fetchone()["n"], 0)
