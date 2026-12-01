"""Safe bracket reset, rollback and concurrent requests on isolated PostgreSQL."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch

import psycopg

import test_g16 as fixtures
from joinforce.matches import queries


class ResetTests(unittest.TestCase):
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
        self.path = "/matches/tournaments/1/bracket/reset"

    def reset(self, client=None, **values):
        return self.t.post(client or self.t.organizer, self.path, **{"confirm": "yes", **values})

    def matches(self):
        return self.t.conn.execute("SELECT * FROM match_details ORDER BY match_id").fetchall()

    def status(self):
        return self.t.conn.execute("SELECT status FROM tournaments WHERE tournament_id=1").fetchone()["status"]

    def test_reset_preserves_entries_and_rosters_then_regenerates(self):
        entries = self.t.conn.execute("SELECT * FROM tournament_registrations ORDER BY registration_id").fetchall()
        rosters = self.t.conn.execute("SELECT * FROM tournament_rosters ORDER BY registration_id,user_id").fetchall()
        self.assertIn("7 maç kaldırılacak", self.t.organizer.get(self.path).get_data(as_text=True))
        self.assertEqual(len(self.matches()), 7)  # GET is read-only.
        self.assertEqual(self.reset().status_code, 303)
        self.assertEqual(self.matches(), [])
        self.assertEqual(self.status(), "open")
        self.assertEqual(self.t.conn.execute("SELECT * FROM tournament_registrations ORDER BY registration_id").fetchall(), entries)
        self.assertEqual(self.t.conn.execute("SELECT * FROM tournament_rosters ORDER BY registration_id,user_id").fetchall(), rosters)
        self.assertEqual(self.reset().status_code, 400)
        captain = self.t.login(self.t.players[0][0])
        self.assertIn('name="user_ids"', captain.get("/tournaments/registrations/1/roster").get_data(as_text=True))
        order = ["8", "1", "7", "2", "6", "3", "5", "4"]
        self.assertEqual(self.t.post(self.t.organizer, "/matches/tournaments/1/bracket",
                                    pairing_mode="manual", registration_ids=order).status_code, 303)
        rows = self.t.conn.execute("SELECT participant1_id,participant2_id FROM match_details WHERE round_no=1 ORDER BY slot_no").fetchall()
        self.assertEqual([p for row in rows for p in row.values()], list(map(int, order)))
        self.assertEqual(len(self.matches()), 7)
        self.assertEqual(self.status(), "locked")

    def test_ownership_csrf_confirmation_and_active_account(self):
        before = self.matches()
        other = self.t.login(self.t.add_user("other-organizer", "organizer"))
        captain = self.t.login(self.t.players[0][0])
        for client in [other, captain, self.t.admin]:
            self.assertEqual(client.get(self.path).status_code, 403)
            self.assertEqual(self.reset(client).status_code, 403)
        self.assertEqual(self.t.app.test_client().post(self.path).status_code, 302)
        self.assertEqual(self.reset(csrf_token="bad").status_code, 400)
        self.assertEqual(self.reset(confirm="").status_code, 400)
        with self.t.organizer.session_transaction() as session:
            token = session["auth_csrf"]
        self.t.conn.execute("UPDATE users SET is_active=false WHERE user_id=2")
        self.assertEqual(self.t.organizer.post(self.path, data={"csrf_token": token, "confirm": "yes"}).status_code, 302)
        self.assertEqual(self.matches(), before)
        self.assertEqual(self.status(), "locked")

    def test_started_completed_and_terminal_tournaments_refuse_reset(self):
        match_id = self.matches()[0]["match_id"]
        for status in ["in_progress", "completed"]:
            self.t.conn.execute("UPDATE matches SET status=%s WHERE match_id=%s", (status, match_id))
            before = self.matches()
            self.assertEqual(self.reset().status_code, 400)
            self.assertEqual(self.matches(), before)
            self.assertEqual(self.status(), "locked")
        self.t.conn.execute("UPDATE matches SET status='pending'")
        before = self.matches()
        for status in ["ongoing", "completed", "open", "draft", "cancelled"]:
            self.t.conn.execute("UPDATE tournaments SET status=%s WHERE tournament_id=1", (status,))
            self.assertEqual(self.reset().status_code, 400)
            self.assertEqual(self.matches(), before)
            self.assertEqual(self.status(), status)

    def test_failure_after_delete_restores_links_matches_and_status(self):
        before = self.matches()
        def fail(conn, tournament_id):
            conn.execute("SELECT 1 / 0")
        with patch.object(queries, "reopen_tournament", side_effect=fail):
            with self.assertRaises(psycopg.errors.DivisionByZero):
                self.reset()
        self.assertEqual(self.matches(), before)
        self.assertEqual(self.status(), "locked")
        self.assertEqual(self.reset().status_code, 303)

    def test_two_resets_are_serialized(self):
        barrier = Barrier(2, timeout=10)
        clients = [self.t.login(2), self.t.login(2)]
        tokens = []
        for client in clients:
            client.get(self.path)
            with client.session_transaction() as session:
                tokens.append(session["auth_csrf"])
        def run(index):
            barrier.wait()
            return clients[index].post(self.path, data={"confirm": "yes", "csrf_token": tokens[index]}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(run, range(2))), [303, 400])
        self.assertEqual(self.matches(), [])
        self.assertEqual(self.status(), "open")

    def test_locked_match_is_rechecked_after_concurrent_status_update(self):
        client = self.t.organizer
        client.get(self.path)
        with client.session_transaction() as session:
            token = session["auth_csrf"]
        reached = Event()
        original = queries.lock_matches
        def observed(conn, tournament_id):
            conn.execute("SET LOCAL statement_timeout='5s'")
            reached.set()
            return original(conn, tournament_id)
        match_id = self.matches()[0]["match_id"]
        with patch.object(queries, "lock_matches", side_effect=observed), ThreadPoolExecutor(max_workers=1) as pool:
            with self.t.conn.transaction():
                self.t.conn.execute("UPDATE matches SET status='in_progress' WHERE match_id=%s", (match_id,))
                future = pool.submit(client.post, self.path, data={"confirm": "yes", "csrf_token": token})
                self.assertTrue(reached.wait(5))
            self.assertEqual(future.result(timeout=10).status_code, 400)
        self.assertEqual(len(self.matches()), 7)
        self.assertEqual(self.status(), "locked")
