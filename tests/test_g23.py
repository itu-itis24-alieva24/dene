"""Start readiness, lifecycle and atomic races using isolated PostgreSQL."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import psycopg
import test_g16 as fixtures
from joinforce.matches import queries


class StartTests(unittest.TestCase):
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
        self.assertEqual(self.t.post(self.t.organizer, '/matches/tournaments/1/bracket').status_code, 303)
        self.first = self.t.conn.execute('SELECT * FROM match_details WHERE round_no=1 ORDER BY slot_no').fetchall()
        self.mid = self.first[0]['match_id']
        self.semi = self.first[0]['next_match_id']

    def start(self, mid=None, client=None, **values):
        return self.t.post(client or self.t.organizer, f'/matches/{mid or self.mid}/start', **values)

    def state(self):
        return self.t.conn.execute('SELECT match_id,status FROM match_details ORDER BY match_id').fetchall(), self.t.conn.execute('SELECT status FROM tournaments WHERE tournament_id=1').fetchone()['status']

    def test_unready_then_first_match_starts_and_blocks_reset_cancel(self):
        before = self.state()
        self.assertEqual(self.start(self.semi).status_code, 400)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.start().status_code, 303)
        self.assertEqual(self.state()[1], 'ongoing')
        self.assertEqual(self.t.conn.execute('SELECT status FROM match_details WHERE match_id=%s', (self.mid,)).fetchone()['status'], 'in_progress')
        after = self.state()
        self.assertEqual(self.start().status_code, 400)
        self.assertEqual(self.t.post(self.t.organizer, '/matches/tournaments/1/bracket/reset', confirm='yes').status_code, 400)
        self.assertEqual(self.t.post(self.t.organizer, '/tournaments/1/cancel', confirm='yes').status_code, 400)
        self.assertEqual(self.state(), after)
        visitor = self.t.app.test_client()
        for path in [f'/matches/{self.mid}', '/matches/tournaments/1/schedule', '/matches/tournaments/1/bracket']:
            html = visitor.get(path).get_data(as_text=True)
            self.assertIn('Sürüyor', html)
            self.assertNotIn('Maçı başlat', html)
        self.assertEqual(self.start(self.first[1]['match_id']).status_code, 303)

    def test_predecessors_must_both_be_completed_even_when_opponents_known(self):
        self.t.conn.execute('INSERT INTO match_participants VALUES(%s,1,1),(%s,2,3)',(self.semi,self.semi))
        for status in ['pending', 'in_progress']:
            self.t.conn.execute('UPDATE matches SET status=%s WHERE match_id=%s', (status, self.mid))
            self.t.conn.execute("UPDATE matches SET status='completed' WHERE match_id=%s", (self.first[1]['match_id'],))
            self.assertEqual(self.start(self.semi).status_code, 400)
        self.t.conn.execute("UPDATE matches SET status='completed' WHERE match_id IN (SELECT source_match_id FROM match_advancements WHERE target_match_id=%s)", (self.semi,))
        self.assertEqual(self.start(self.semi).status_code, 303)

    def test_permissions_csrf_privacy_and_rejected_participant(self):
        before = self.state()
        other = self.t.login(self.t.add_user('start-other', 'organizer'))
        for client in [other, self.t.admin, self.t.login(self.t.players[0][0])]:
            self.assertEqual(self.start(client=client).status_code, 403)
        self.assertEqual(self.t.app.test_client().post(f'/matches/{self.mid}/start').status_code, 302)
        self.assertEqual(self.start(csrf_token='bad').status_code, 400)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.t.conn.execute("UPDATE tournament_registrations SET status='rejected' WHERE registration_id=1")
        with patch.object(queries,'accepted_participants',return_value=[]):
            self.assertEqual(self.start().status_code, 400)
        self.assertEqual(self.state(), before)
        self.t.conn.execute("UPDATE tournaments SET status='draft' WHERE tournament_id=1")
        self.assertEqual(self.t.app.test_client().get(f'/matches/{self.mid}').status_code, 404)
        self.assertEqual(other.get(f'/matches/{self.mid}').status_code, 404)
        self.assertEqual(self.t.organizer.get('/matches/2147483648').status_code, 404)

    def test_stale_state_and_failed_tournament_update_roll_back(self):
        before = self.state()
        def fail(conn, tid):
            conn.execute('SELECT 1 / 0')
        with patch.object(queries, 'mark_tournament_ongoing', side_effect=fail):
            with self.assertRaises(psycopg.errors.DivisionByZero):
                self.start()
        self.assertEqual(self.state(), before)
        for status in ['open', 'completed', 'cancelled']:
            self.t.conn.execute('UPDATE tournaments SET status=%s WHERE tournament_id=1', (status,))
            self.assertEqual(self.start().status_code, 400)
        self.assertEqual(self.state()[0], before[0])

    def test_concurrent_start_once_and_start_reset_race(self):
        def race(paths):
            clients = [self.t.login(2), self.t.login(2)]
            tokens = []
            for client in clients:
                client.get('/accounts/me')
                with client.session_transaction() as session:
                    tokens.append(session['auth_csrf'])
            barrier = Barrier(2, timeout=10)
            def run(i):
                barrier.wait()
                return clients[i].post(paths[i], data={'csrf_token': tokens[i], 'confirm': 'yes'}).status_code
            with ThreadPoolExecutor(max_workers=2) as pool:
                return list(pool.map(run, range(2)))
        start_path = f'/matches/{self.mid}/start'
        self.assertEqual(sorted(race([start_path, start_path])), [303, 400])
        # Recreate the fixture before racing a fresh start against a reset.
        self.setUp()
        results = race([f'/matches/{self.mid}/start', '/matches/tournaments/1/bracket/reset'])
        rows, status = self.state()
        if status == 'ongoing':
            self.assertEqual(results, [303, 400])
            self.assertEqual(len(rows), 7)
            self.assertEqual(sum(row['status']=='in_progress' for row in rows), 1)
        else:
            self.assertEqual(status, 'open')
            self.assertIn(results[0], [404, 400])
            self.assertEqual(results[1], 303)
            self.assertEqual(rows, [])
