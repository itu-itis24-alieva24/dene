"""Presentation regressions using the existing disposable PostgreSQL fixture."""

import unittest
from html.parser import HTMLParser

import test_g16 as fixtures


class NavigationParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_sidebar = False
        self.selected = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'aside' and attrs.get('id') == 'navigation':
            self.in_sidebar = True
        if self.in_sidebar and tag == 'a' and attrs.get('aria-current') == 'page':
            self.selected.append(attrs['href'])

    def handle_endtag(self, tag):
        if tag == 'aside':
            self.in_sidebar = False


class PresentationTests(unittest.TestCase):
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

    def test_registration_summary_uses_saved_count_and_protects_private_entries(self):
        self.t.conn.execute('DELETE FROM tournament_rosters WHERE registration_id=1 AND user_id=%s',
                            (self.t.players[0][-1],))
        path = '/tournaments/registrations/1'
        html = self.t.organizer.get(path).get_data(as_text=True)
        self.assertIn('4/5 oyuncu', html)
        self.assertIn('1 oyuncu eksik.', html)
        self.assertEqual(self.t.login(self.t.players[1][0]).get(path).status_code, 404)
        self.assertEqual(self.t.status(), 'pending')
        public = self.t.app.test_client().get('/tournaments/1').get_data(as_text=True)
        self.assertNotIn('Takım 1</strong>', public)

    def test_roster_save_updates_summary_and_csrf_failure_keeps_saved_roster(self):
        captain = self.t.login(self.t.players[0][0])
        path = '/tournaments/registrations/1/roster'
        response = self.t.post(captain, path, user_ids=[str(uid) for uid in self.t.players[0][:4]])
        self.assertEqual(response.status_code, 303)
        self.assertIn('4/5 oyuncu', captain.get('/tournaments/registrations/1').get_data(as_text=True))
        html = captain.get(path).get_data(as_text=True)
        self.assertIn(f"data-saved-ids='{self.t.players[0][:4]}'", html)
        self.assertIn('data-required="5"', html)
        self.assertEqual(captain.post(path, data={'csrf_token': 'wrong', 'user_ids': []}).status_code, 400)
        count = self.t.conn.execute('SELECT count(*) AS n FROM tournament_rosters WHERE registration_id=1').fetchone()['n']
        self.assertEqual(count, 4)

    def test_navigation_has_one_active_link_and_expired_tournament_keeps_its_state(self):
        captain = self.t.login(self.t.players[0][0])
        for client, path, expected in [(captain, '/teams/mine', '/teams/mine'),
                                       (self.t.organizer, '/tournaments/mine', '/tournaments/mine'),
                                       (self.t.organizer, '/tournaments/registrations/1', '/tournaments/mine')]:
            parser = NavigationParser()
            parser.feed(client.get(path).get_data(as_text=True))
            self.assertEqual(parser.selected, [expected])
        self.t.conn.execute("UPDATE tournaments SET registration_deadline=now()-interval '1 day' WHERE tournament_id=1")
        for path in ['/tournaments', '/tournaments/1']:
            html = captain.get(path).get_data(as_text=True)
            self.assertIn('Başvuru süresi doldu', html)
            self.assertNotIn('href="/tournaments/1/apply"', html)
        self.assertEqual(self.t.conn.execute('SELECT status FROM tournaments WHERE tournament_id=1').fetchone()['status'], 'open')
