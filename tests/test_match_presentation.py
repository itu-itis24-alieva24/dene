"""Match UI guards and completed summaries on a disposable real PostgreSQL DB."""
import unittest
import test_g16 as fixtures
from joinforce.matches.services import generate_bracket,start_match,record_result
class MatchPresentationTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  fixtures.DecisionTests.setUpClass();cls.fixture=fixtures.DecisionTests()
 @classmethod
 def tearDownClass(cls):fixtures.DecisionTests.tearDownClass()
 def setUp(self):
  self.t=self.fixture;self.t.setUp()
  for rid in range(1,9):self.t.decide(rid)
  with self.t.app.app_context():generate_bracket(2,1)
 def test_unknown_final_is_disabled_and_links_real_predecessors(self):
  final=self.t.conn.execute('SELECT * FROM match_details WHERE next_match_id IS NULL').fetchone()
  html=self.t.organizer.get(f"/matches/{final['match_id']}").get_data(as_text=True)
  self.assertIn('disabled aria-disabled="true">Maçı başlat',html)
  sources=self.t.conn.execute('SELECT match_id FROM match_details WHERE next_match_id=%s',(final['match_id'],)).fetchall()
  for row in sources:self.assertIn(f'href="/matches/{row["match_id"]}"',html)
  self.assertIn('Yarı final 1 kazananı',html);self.assertIn('Yarı final 2 kazananı',html)
 def test_completed_summary_has_final_score_without_waiting_message_or_unrelated_champion(self):
  rows=self.t.conn.execute('SELECT * FROM match_details ORDER BY round_no,slot_no').fetchall()
  with self.t.app.app_context():
   for row in rows:start_match(2,row['match_id']);record_result(2,row['match_id'],{'score1':'2','score2':'1'})
  page=self.t.app.test_client().get('/matches/tournaments/1/schedule').get_data(as_text=True)
  self.assertIn('Final:',page);self.assertIn('<strong>2 – 1</strong>',page)
  self.assertNotIn('Sıradaki maç',page);self.assertNotIn('Rakipleri belli bekleyen maç yok',page)
  first=self.t.app.test_client().get(f'/matches/{rows[0]["match_id"]}').get_data(as_text=True)
  self.assertNotIn('aria-label="Şampiyon"',first);self.assertIn('aria-label="Maç skoru">2<span>:</span>1',first)
