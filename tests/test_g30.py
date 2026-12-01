"""Q-05 both slot orientations, resultless fixtures and public validation."""
import unittest
import json
import re
from html.parser import HTMLParser

import test_g16 as fixtures
from joinforce.matches.queries import head_to_head
from joinforce.matches.services import generate_bracket,start_match,record_result,save_schedule,change_result


class HeadToHeadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.DecisionTests.setUpClass()
        cls.fixture=fixtures.DecisionTests()

    @classmethod
    def tearDownClass(cls):
        fixtures.DecisionTests.tearDownClass()

    def setUp(self):
        self.t=self.fixture
        self.t.setUp()
        for rid in range(1,9):
            self.assertEqual(self.t.decide(rid).status_code,303)
        with self.t.app.app_context():
            generate_bracket(2,1)
            self.mid=self.t.conn.execute('SELECT match_id FROM match_details WHERE round_no=1 AND slot_no=1').fetchone()['match_id']
            save_schedule(2,self.mid,'2099-01-02T20:00')
            start_match(2,self.mid)
            record_result(2,self.mid,{'score1':'13','score2':'8'})
        self.second=self.clone('Ters taraflı plan')

    def clone(self,name,status='locked'):
        tid=self.t.conn.execute("INSERT INTO tournaments(game_id,organizer_id,name,capacity,registration_deadline,start_at,status) VALUES(1,2,%s,8,'2099-01-01','2099-01-02','open') RETURNING tournament_id",(name,)).fetchone()['tournament_id']
        ids=[]
        for rid in range(1,9):
            team=self.t.conn.execute('SELECT team_id FROM tournament_registrations WHERE registration_id=%s',(rid,)).fetchone()['team_id']
            new=self.t.conn.execute("INSERT INTO tournament_registrations(tournament_id,team_id,status) VALUES(%s,%s,'accepted') RETURNING registration_id",(tid,team)).fetchone()['registration_id']
            self.t.conn.execute('INSERT INTO tournament_rosters SELECT %s,user_id FROM tournament_rosters WHERE registration_id=%s',(new,rid))
            ids.append(new)
        with self.t.app.app_context():
            generate_bracket(2,tid,[ids[1],ids[0],*ids[2:]])
            mid=self.t.conn.execute('SELECT match_id FROM match_details WHERE tournament_id=%s AND round_no=1 AND slot_no=1',(tid,)).fetchone()['match_id']
            save_schedule(2,mid,'2099-01-03T20:00')
        if status!='locked':
            self.t.conn.execute('UPDATE tournaments SET status=%s WHERE tournament_id=%s',(status,tid))
        return tid

    def report(self,a=1,b=2):
        with self.t.app.app_context():
            return head_to_head(a,b)

    def test_both_orientations_same_two_meetings_one_win(self):
        a=self.report()
        b=self.report(2,1)
        self.assertEqual((a['meeting_count'],a['played_count'],a['wins_a'],a['wins_b']),(2,1,1,0))
        self.assertEqual((b['meeting_count'],b['played_count'],b['wins_a'],b['wins_b']),(2,1,0,1))
        self.assertEqual(a['meetings'],b['meetings'])
        self.assertEqual({(m['team1_id'],m['team2_id']) for m in a['meetings']},{(1,2),(2,1)})
        visitor=self.t.app.test_client()
        response=visitor.get('/matches/compare?team_a=1&team_b=2')
        self.assertEqual(response.status_code,200)
        html=response.get_data(as_text=True)
        for text in ['Skor: 13 – 8','Kazanan: Takım 1','03.01.2099 20:00','Çeyrek final','Türkiye saati','Onaylanmış sonuç yok']:
            self.assertIn(text,html)
        self.assertIn(f'/matches/{self.mid}',html)

    def test_drafts_cancellations_and_unconfirmed_results_do_not_count_as_played(self):
        self.clone('Gizli Taslak','draft')
        self.clone('İptal Örneği','cancelled')
        self.assertEqual(self.report()['meeting_count'],2)
        html=self.t.app.test_client().get('/matches/compare?team_a=1&team_b=2').get_data(as_text=True)
        self.assertNotIn('Gizli Taslak',html)
        self.assertNotIn('İptal Örneği',html)
        self.t.conn.execute('DELETE FROM match_results WHERE match_id=%s',(self.mid,))
        report=self.report()
        self.assertEqual((report['meeting_count'],report['played_count'],report['wins_a'],report['wins_b']),(2,0,0,0))
        self.t.conn.execute('INSERT INTO match_results(match_id,score1,score2,winner_registration_id,recorded_by) VALUES(%s,13,8,1,2)',(self.mid,))
        self.t.conn.execute("UPDATE matches SET status='in_progress' WHERE match_id=%s",(self.mid,))
        self.assertEqual(self.report()['played_count'],0)

    def test_empty_pair_and_optional_dates(self):
        report=self.report(1,3)
        self.assertEqual((report['meeting_count'],report['played_count'],report['wins_a'],report['wins_b']),(0,0,0,0))
        self.assertEqual(report['meetings'],[])
        visitor=self.t.app.test_client()
        html=visitor.get('/matches/compare?team_a=1&team_b=3').get_data(as_text=True)
        self.assertIn('henüz yayımlanmış bir karşılaşması yok',html)
        self.t.conn.execute('UPDATE matches SET scheduled_at=NULL WHERE tournament_id=%s',(self.second,))
        html=visitor.get('/matches/compare?team_a=1&team_b=2').get_data(as_text=True)
        self.assertIn('Maç saati henüz belirlenmedi. Turnuva başlangıcı:',html)

    def test_validation_navigation_and_escaping(self):
        visitor=self.t.app.test_client()
        self.assertEqual(visitor.get('/matches/compare').status_code,200)
        captain=self.t.add_user('g30-other-game')
        other=self.t.conn.execute("INSERT INTO teams(game_id,captain_id,name) VALUES(2,%s,'Başka oyun takımı') RETURNING team_id",(captain,)).fetchone()['team_id']
        for query in ['team_a=1','team_a=1&team_b=1',f'team_a=1&team_b={other}',
                      'team_a=999999&team_b=2','team_a=2147483648&team_b=2',
                      'team_a=abc&team_b=2','team_a=1%20OR%201=1&team_b=2','team_a=0&team_b=2']:
            self.assertEqual(visitor.get('/matches/compare?'+query).status_code,400)
        self.assertEqual(visitor.post('/matches/compare').status_code,405)
        self.t.conn.execute("UPDATE teams SET name='<script>bad()</script>' WHERE team_id=1")
        html=visitor.get('/matches/compare?team_a=1&team_b=2').get_data(as_text=True)
        self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('<script>bad()',html)
        self.assertIn('aria-current="page"',html)
        self.assertIn('/matches/compare',visitor.get('/').get_data(as_text=True))

    def test_score_correction_and_undo_update_wins(self):
        with self.t.app.app_context():
            change_result(2,self.mid,{'action':'correct','score1':'8','score2':'13'})
        report=self.report()
        self.assertEqual((report['played_count'],report['wins_a'],report['wins_b']),(1,0,1))
        with self.t.app.app_context():
            change_result(2,self.mid,{'action':'undo','confirm':'yes'})
        report=self.report()
        self.assertEqual((report['meeting_count'],report['played_count'],report['wins_a'],report['wins_b']),(2,0,0,0))

    def test_game_filter_scopes_options_and_old_links_infer_game(self):
        captain=self.t.add_user('g30-game-filter')
        other=self.t.conn.execute("INSERT INTO teams(game_id,captain_id,name) VALUES(2,%s,'Diğer Oyun Seçeneği') RETURNING team_id",(captain,)).fetchone()['team_id']
        class Options(HTMLParser):
            def __init__(self):super().__init__();self.key=None;self.values={}
            def handle_starttag(self,tag,attrs):
                attrs=dict(attrs)
                if tag=='select':self.key=attrs.get('name');self.values[self.key]=[]
                elif tag=='option' and self.key and attrs.get('value'):self.values[self.key].append(attrs['value'])
            def handle_endtag(self,tag):
                if tag=='select':self.key=None
        visitor=self.t.app.test_client()
        for game,expected in [(1,{str(i) for i in range(1,10)}),(2,{str(other)})]:
            response=visitor.get(f'/matches/compare?game_id={game}')
            self.assertEqual(response.status_code,200)
            parsed=Options();parsed.feed(response.get_data(as_text=True))
            self.assertEqual(set(parsed.values['team_a']),expected)
            self.assertEqual(set(parsed.values['team_b']),expected)
        old=visitor.get(f'/matches/compare?team_a={other}&team_b={other}').get_data(as_text=True)
        self.assertIn('value="2" selected',old)
        self.assertNotIn('value="1" selected',old)
        self.assertEqual(visitor.get(f'/matches/compare?game_id=2&team_a=1&team_b=2').status_code,400)
        for value in ['999999','abc','2147483648']:
            self.assertEqual(visitor.get('/matches/compare?game_id='+value).status_code,400)
        self.assertEqual(visitor.get('/matches/compare?game_id=1&team_a=1&team_b=2').status_code,200)

    def test_known_bracket_opponents_have_comparison_links_and_future_matches_do_not(self):
        visitor=self.t.app.test_client()
        html=visitor.get('/matches/tournaments/1/bracket').get_data(as_text=True)
        from html.parser import HTMLParser
        class Tiles(HTMLParser):
            def __init__(self): super().__init__(); self.current=None; self.depth=0; self.tiles=[]
            def handle_starttag(self,tag,attrs):
                attrs=dict(attrs)
                if tag=='article' and attrs.get('class')=='match-tile': self.current=[]
                if tag=='a' and self.current is not None:self.current.append(attrs.get('href'))
            def handle_endtag(self,tag):
                if tag=='article' and self.current is not None:self.tiles.append(self.current);self.current=None
        parser=Tiles();parser.feed(html)
        self.assertEqual(len(parser.tiles),7)
        comparison='/matches/compare?game_id=1&team_a=1&team_b=2'
        self.assertTrue(any(comparison in tile and f'/matches/{self.mid}' in tile for tile in parser.tiles))
        future=next(tile for tile in parser.tiles if '/matches/1' in tile)
        self.assertFalse(any('/matches/compare?' in link for link in future))
        self.assertIn('Maç detayı',html)
        detail=visitor.get(f'/matches/{self.mid}').get_data(as_text=True)
        self.assertIn('/matches/compare?game_id=1&amp;team_a=1&amp;team_b=2',detail)
        self.assertEqual(visitor.get(comparison).status_code,200)
