"""New normalized graph constraints and last-admin concurrency, real PostgreSQL."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
import psycopg
import test_g16 as fixtures
import test_g32 as helpers
from database.manage import migrate
from joinforce.db import get_db
from joinforce.matches.services import generate_bracket

class NormalizedGraphTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  fixtures.DecisionTests.setUpClass();cls.t=fixtures.DecisionTests()
 @classmethod
 def tearDownClass(cls):fixtures.DecisionTests.tearDownClass()
 def setUp(self):
  self.t.setUp()
  for rid in range(1,9):self.assertEqual(self.t.decide(rid).status_code,303)
  with self.t.app.app_context():generate_bracket(2,1)
  self.rows=self.t.conn.execute('SELECT * FROM match_details ORDER BY round_no,slot_no').fetchall()
 def test_physical_shape_unknown_roles_and_final_have_no_placeholder_rows(self):
  cols={r['column_name'] for r in self.t.conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name='matches'")}
  self.assertEqual(cols,{'match_id','tournament_id','round_no','slot_no','scheduled_at','status'})
  self.assertEqual(self.t.conn.execute('SELECT count(*) AS n FROM match_participants').fetchone()['n'],8)
  self.assertEqual(self.t.conn.execute('SELECT count(*) AS n FROM match_advancements').fetchone()['n'],6)
  final=self.rows[-1]['match_id']
  self.assertEqual(self.t.conn.execute('SELECT count(*) AS n FROM match_advancements WHERE source_match_id=%s',(final,)).fetchone()['n'],0)
  self.assertEqual(self.t.conn.execute('SELECT count(*) AS n FROM match_participants WHERE match_id=%s',(final,)).fetchone()['n'],0)
 def test_invalid_roles_edges_and_incomplete_commits_are_rejected(self):
  first=self.rows[0];other=self.rows[1];final=self.rows[-1]
  statements=[
   ('INSERT INTO match_participants VALUES(%s,1,1)',(first['match_id'],)),
   ('INSERT INTO match_participants VALUES(%s,3,1)',(final['match_id'],)),
   ('UPDATE match_participants SET registration_id=1 WHERE match_id=%s AND side=2',(first['match_id'],)),
   ('INSERT INTO match_advancements VALUES(%s,%s,1)',(final['match_id'],final['match_id'])),
   ('INSERT INTO match_advancements VALUES(%s,%s,1)',(final['match_id'],first['match_id'])),
   ('UPDATE match_advancements SET target_match_id=%s,target_slot=1 WHERE source_match_id=%s',(first['next_match_id'],other['match_id'])),
   ('UPDATE match_advancements SET target_match_id=%s WHERE source_match_id=%s',(final['match_id'],first['match_id'])),
   ('DELETE FROM match_participants WHERE match_id=%s AND side=1',(first['match_id'],)),
   ('DELETE FROM match_advancements WHERE source_match_id=%s',(first['match_id'],)),
   ('DELETE FROM matches WHERE match_id=%s',(first['match_id'],)),
   ('UPDATE matches SET slot_no=99 WHERE match_id=%s',(first['match_id'],)),
  ]
  for statement,params in statements:
   with self.subTest(statement=statement),self.assertRaises(psycopg.errors.IntegrityError):
    self.t.conn.execute(statement,params)
  self.assertEqual(self.t.conn.execute('SELECT * FROM match_details ORDER BY round_no,slot_no').fetchall(),self.rows)
 def test_parent_registration_and_match_changes_cannot_bypass_constraints(self):
  with self.assertRaises(psycopg.errors.CheckViolation):
   self.t.conn.execute("UPDATE tournament_registrations SET status='rejected' WHERE registration_id=1")
  with self.assertRaises(psycopg.errors.CheckViolation):
   self.t.conn.execute('UPDATE tournaments SET capacity=16 WHERE tournament_id=1')
  with self.assertRaises(psycopg.errors.IntegrityError):
   self.t.conn.execute('UPDATE match_participants SET registration_id=3 WHERE match_id=%s AND side=1',(self.rows[0]['match_id'],))
 def test_deferred_check_allows_replacing_role_within_transaction(self):
  first=self.rows[0]
  with self.t.conn.transaction():
   self.t.conn.execute('DELETE FROM match_participants WHERE match_id=%s AND side=1',(first['match_id'],))
   self.t.conn.execute('INSERT INTO match_participants VALUES(%s,1,1)',(first['match_id'],))
  self.assertEqual(self.t.conn.execute('SELECT * FROM match_details ORDER BY round_no,slot_no').fetchall(),self.rows)
 def participant_race(self,isolation):
  # Two writers to distinct matches must not commit the same entry in a round.
  barrier=Barrier(2)
  mids=[r['match_id'] for r in self.rows if r['round_no']==2]
  def run(mid):
   with psycopg.connect(self.t.dsn,autocommit=True) as c:
    try:
     with c.transaction():
      c.execute('SET TRANSACTION ISOLATION LEVEL '+isolation)
      c.execute("SET LOCAL statement_timeout='5s'")
      c.execute('INSERT INTO match_participants VALUES(%s,1,1)',(mid,))
      barrier.wait(5)
     return 'committed'
    except (psycopg.errors.CheckViolation,psycopg.errors.SerializationFailure):return 'rejected'
  with ThreadPoolExecutor(max_workers=2) as pool:out=list(pool.map(run,mids))
  self.assertEqual(sorted(out),['committed','rejected'])

 def test_new_participant_race_read_committed(self): self.participant_race('READ COMMITTED')
 def test_new_participant_race_repeatable_read(self): self.participant_race('REPEATABLE READ')
 def test_roster_parent_change_cannot_introduce_round_player_duplicate(self):
  player=self.t.players[0][0]
  with self.assertRaises(psycopg.errors.CheckViolation):
   self.t.conn.execute('INSERT INTO tournament_rosters VALUES(2,%s)',(player,))

class LastAdminTests(unittest.TestCase):
 def setUp(self):
  self.h=helpers.SeasonTests();self.h.setUp();self.app=self.h.app(prefix='joinforce_test_norm_admin_')
  with self.app.app_context():migrate(get_db())
  self.password='Norm1-Demo-Only-2026!'
 def tearDown(self):self.h.tearDown()
 def admin(self,n):
  email=f'normadmin{n}@example.test'
  r=self.app.test_cli_runner().invoke(args=['create-local-admin','--email',email,'--nickname',f'Admin{n}','--display-name',f'Admin {n}','--password',self.password])
  self.assertEqual(r.exit_code,0,r.output)
  c=self.app.test_client();c.get('/accounts/login')
  with c.session_transaction() as s:token=s['auth_csrf']
  self.assertEqual(c.post('/accounts/login',data=dict(email=email,password=self.password,csrf_token=token)).status_code,303)
  with self.app.app_context():uid=get_db().execute('SELECT user_id FROM users WHERE email=%s',(email,)).fetchone()['user_id']
  c.get('/accounts/me/delete')
  with c.session_transaction() as s:token=s['auth_csrf']
  return c,dict(user_id=str(uid),password=self.password,confirm='yes',confirmation='SİL',csrf_token=token)
 def count(self):
  with self.app.app_context():return get_db().execute("SELECT count(*) AS n FROM users WHERE role='admin' AND is_active").fetchone()['n']
 def test_last_admin_rejected_and_session_management_remains_usable(self):
  c,data=self.admin(1);r=c.post('/accounts/me/delete',data=data)
  self.assertEqual(r.status_code,400);self.assertIn('Son aktif yönetici',r.get_data(as_text=True))
  self.assertEqual(self.count(),1);self.assertEqual(c.get('/accounts/admin/users').status_code,200)
  for override in [dict(password='wrong'),dict(csrf_token='wrong')]:
   self.assertEqual(c.post('/accounts/me/delete',data={**data,**override}).status_code,400)
  self.assertEqual(self.count(),1)
 def test_two_concurrent_admin_deletions_leave_one_active_admin(self):
  clients=[self.admin(1),self.admin(2)];barrier=Barrier(2)
  def remove(pair):barrier.wait(5);return pair[0].post('/accounts/me/delete',data=pair[1]).status_code
  with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(remove,clients))
  self.assertEqual(sorted(statuses),[303,400]);self.assertEqual(self.count(),1)
 def test_admin_creation_does_not_promote_existing_normal_account(self):
  c,data=self.admin(1)
  duplicate=self.app.test_cli_runner().invoke(args=['create-local-admin','--email','normadmin1@example.test','--nickname','Other','--display-name','Other','--password',self.password])
  self.assertNotEqual(duplicate.exit_code,0);self.assertEqual(self.count(),1)
