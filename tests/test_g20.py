"""G20 bracket acceptance checks using isolated PostgreSQL fixture data."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch

import psycopg

import test_g16 as fixtures
from joinforce.matches import queries
from joinforce.matches.services import generate_bracket
from joinforce.tournaments.services import TournamentError


class BracketTests(unittest.TestCase):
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

    def accept(self, count):
        for registration_id in range(1,count+1):
            self.assertEqual(self.t.decide(registration_id).status_code,303)

    def create(self, client=None, **values):
        return self.t.post(client or self.t.organizer,"/matches/tournaments/1/bracket",**values)

    def matches(self):
        return self.t.conn.execute("SELECT * FROM match_details ORDER BY round_no,slot_no").fetchall()

    def test_bracket_render_during_last_acceptance_or_rejection_uses_one_entry_list(self):
        for initial_count, action, final_count in [(7, 'accept', 8), (8, 'reject', 7)]:
            if action == 'reject':
                self.setUp()
            self.accept(initial_count)
            viewer = self.t.login(2)
            read, proceed = Event(), Event()
            original = queries.accepted_entries
            def paused(conn, tournament_id):
                rows = original(conn, tournament_id)
                read.set()
                if not proceed.wait(5):
                    raise TimeoutError('Concurrent registration decision did not complete')
                return rows
            with patch.object(queries, 'accepted_entries', side_effect=paused), ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(viewer.get, '/matches/tournaments/1/bracket')
                try:
                    self.assertTrue(read.wait(5))
                    self.assertEqual(self.t.decide(8, action).status_code, 303)
                finally:
                    proceed.set()
                response = future.result(timeout=10)
            self.assertEqual(response.status_code, 200)
            html = response.get_data(as_text=True)
            self.assertIn(f'{initial_count}/8 takım kabul edildi', html)
            self.assertEqual('name="registration_ids"' in html, initial_count == 8)
            refreshed = viewer.get('/matches/tournaments/1/bracket').get_data(as_text=True)
            self.assertIn(f'{final_count}/8 takım kabul edildi', refreshed)
            self.assertEqual('name="registration_ids"' in refreshed, final_count == 8)
            self.assertEqual(self.matches(), [])

    def test_seven_then_eight_and_locked_old_forms(self):
        self.accept(7)
        self.assertEqual(self.create().status_code,400)
        self.assertEqual(self.matches(),[])
        self.assertEqual(self.t.decide(8).status_code,303)
        self.assertEqual(self.create().status_code,303)
        rows=self.matches()
        self.assertEqual(len(rows),7)
        self.assertEqual([sum(row["round_no"]==r for row in rows) for r in [1,2,3]],[4,2,1])
        participants=[p for row in rows if row["round_no"]==1 for p in [row["participant1_id"],row["participant2_id"]]]
        self.assertEqual(participants,list(range(1,9)))
        self.assertTrue(all(row["participant1_id"] is None and row["participant2_id"] is None for row in rows if row["round_no"]>1))
        self.assertIsNone(rows[-1]["next_match_id"])
        self.assertIsNone(rows[-1]["next_slot"])
        by_id={row["match_id"]:row for row in rows}
        for row in rows[:-1]:
            target=by_id[row["next_match_id"]]
            self.assertEqual(target["round_no"],row["round_no"]+1)
            self.assertEqual(target["slot_no"],(row["slot_no"]+1)//2)
            self.assertEqual(row["next_slot"],1 if row["slot_no"]%2 else 2)
        self.assertEqual(self.create().status_code,400)
        self.assertEqual(self.matches(),rows)
        self.assertEqual(self.t.conn.execute("SELECT status FROM tournaments WHERE tournament_id=1").fetchone()["status"],"locked")
        captain=self.t.login(self.t.players[0][0])
        for path,data in [
            ("/tournaments/registrations/1/roster",{"user_ids":[]}),
            ("/tournaments/registrations/1/change",{"action":"withdraw"}),
            ("/tournaments/registrations/1/change",{"action":"delete","confirm":"yes"}),
            ("/tournaments/1/apply",{"team_id":"1"}),
        ]:
            self.assertEqual(self.t.post(captain,path,**data).status_code,400)
        self.assertEqual(self.t.post(self.t.organizer,"/tournaments/1/cancel",confirm="yes").status_code,400)
        response=self.t.app.test_client().get("/matches/tournaments/1/bracket")
        self.assertEqual(response.status_code,200)
        html=response.get_data(as_text=True)
        self.assertIn("3 tur · 7 maç",html)
        self.assertIn("Çeyrek final",html)
        self.assertIn("Yarı final",html)
        self.assertIn("Final",html)
        self.assertEqual(html.count('class="match-tile"'),7)

    def test_permissions_csrf_and_stale_eligibility(self):
        self.accept(8)
        captain=self.t.login(self.t.players[0][0])
        self.assertEqual(self.create(captain).status_code,403)
        self.assertEqual(self.create(csrf_token="bad").status_code,400)
        # Simulate a stale accepted record to ensure generation revalidates it.
        self.t.conn.execute("UPDATE users SET is_active=false WHERE user_id=%s",(self.t.players[0][-1],))
        self.assertEqual(self.create().status_code,400)
        self.assertEqual(self.matches(),[])
        self.t.conn.execute("UPDATE users SET is_active=true WHERE user_id=%s",(self.t.players[0][-1],))
        self.t.conn.execute("DELETE FROM tournament_rosters WHERE registration_id=1 AND user_id=%s",(self.t.players[0][-1],))
        self.assertEqual(self.create().status_code,400)
        self.assertEqual(self.matches(),[])

    def test_manual_pairings_persist_in_selected_order_and_cannot_be_replaced(self):
        self.accept(8)
        html=self.t.organizer.get("/matches/tournaments/1/bracket").get_data(as_text=True)
        self.assertIn("İlk tur eşleşmelerini kendim belirle",html)
        order=[8,1,7,2,6,3,5,4]
        self.assertEqual(self.create(pairing_mode="manual",registration_ids=list(map(str,order))).status_code,303)
        rows=self.matches()
        actual=[p for row in rows if row["round_no"]==1
                for p in [row["participant1_id"],row["participant2_id"]]]
        self.assertEqual(actual,order)
        self.assertEqual(self.create(pairing_mode="manual",registration_ids=list(map(str,reversed(order)))).status_code,400)
        self.assertEqual(self.matches(),rows)
        html=self.t.organizer.get("/matches/tournaments/1/bracket").get_data(as_text=True)
        self.assertNotIn("İlk tur eşleşmelerini kendim belirle",html)

    def test_manual_invalid_pairings_leave_tournament_open_and_preserve_choices(self):
        self.accept(8)
        for order in [[],["1"]*8,list(map(str,range(1,8))),
                      list(map(str,range(1,10))),["9","2","3","4","5","6","7","8"],
                      ["no","2","3","4","5","6","7","8"],
                      ["","2","3","4","5","6","7","8"]]:
            with self.subTest(order=order):
                response=self.create(pairing_mode="manual",registration_ids=order)
                self.assertEqual(response.status_code,400)
                self.assertEqual(self.matches(),[])
                self.assertEqual(self.t.conn.execute("SELECT status FROM tournaments WHERE tournament_id=1").fetchone()["status"],"open")
        response=self.create(pairing_mode="manual",registration_ids=["8","8","7","2","6","3","5","4"])
        self.assertIn('value="8" selected',response.get_data(as_text=True))
        self.assertEqual(self.create(pairing_mode="unknown").status_code,400)
        self.assertEqual(self.matches(),[])

    def test_generation_rolls_back_on_partial_insert(self):
        self.accept(8)
        original=queries.insert_match
        calls=0
        def fail(*args):
            nonlocal calls
            calls+=1
            if calls==4:
                args[0].execute("SELECT 1 / 0")
            return original(*args)
        with patch.object(queries,"insert_match",side_effect=fail):
            with self.assertRaises(psycopg.errors.DivisionByZero):
                self.create()
        self.assertEqual(self.matches(),[])
        self.assertEqual(self.t.conn.execute("SELECT status FROM tournaments WHERE tournament_id=1").fetchone()["status"],"open")
        self.assertEqual(self.create().status_code,303)

    def test_two_simultaneous_generations_create_one_tree(self):
        self.accept(8)
        barrier=Barrier(2,timeout=10)
        def create(_):
            organizer=self.t.login(2)
            organizer.get("/accounts/me")
            with organizer.session_transaction() as session:
                token=session["auth_csrf"]
            barrier.wait()
            return organizer.post("/matches/tournaments/1/bracket",data={"csrf_token":token}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(create,range(2))),[303,400])
        self.assertEqual(len(self.matches()),7)

    def test_sixteen_and_thirtytwo_counts_and_successors(self):
        for capacity,rounds in [(16,4),(32,5)]:
            with self.subTest(capacity=capacity):
                tournament_id=self.t.conn.execute(
                    """INSERT INTO tournaments(game_id,organizer_id,name,capacity,registration_deadline,start_at,status)
                       VALUES(1,2,%s,%s,'2099-01-01','2099-01-02','open') RETURNING tournament_id""",
                    (f"Test {capacity}",capacity),
                ).fetchone()["tournament_id"]
                registration_ids=[]
                for number in range(capacity):
                    players=[self.t.add_user(f"c{capacity}t{number}p{p}") for p in range(5)]
                    team_id=self.t.conn.execute(
                        "INSERT INTO teams(game_id,captain_id,name) VALUES(1,%s,%s) RETURNING team_id",
                        (players[0],f"C{capacity}T{number}"),
                    ).fetchone()["team_id"]
                    registration_id=self.t.conn.execute(
                        "INSERT INTO tournament_registrations(tournament_id,team_id,status) VALUES(%s,%s,'accepted') RETURNING registration_id",
                        (tournament_id,team_id),
                    ).fetchone()["registration_id"]
                    registration_ids.append(registration_id)
                    for player in players:
                        self.t.conn.execute("INSERT INTO team_members(team_id,user_id,status) VALUES(%s,%s,'active')",(team_id,player))
                        self.t.conn.execute("INSERT INTO tournament_rosters VALUES(%s,%s)",(registration_id,player))
                with self.t.app.app_context():
                    self.assertEqual(generate_bracket(2,tournament_id,list(reversed(registration_ids))),capacity-1)
                first_round=self.t.conn.execute(
                    "SELECT participant1_id,participant2_id FROM match_details WHERE tournament_id=%s AND round_no=1 ORDER BY slot_no",
                    (tournament_id,),
                ).fetchall()
                self.assertEqual([p for row in first_round for p in row.values()],list(reversed(registration_ids)))
                result=self.t.conn.execute(
                    "SELECT count(*) AS matches,max(round_no) AS rounds FROM match_details WHERE tournament_id=%s",
                    (tournament_id,),
                ).fetchone()
                self.assertEqual(result,{"matches":capacity-1,"rounds":rounds})

    def test_database_structure_restrictions(self):
        self.accept(8)
        self.create()
        first=self.matches()[0]
        final=self.matches()[-1]
        for statement,params in [
            ("UPDATE match_advancements SET target_match_id=source_match_id WHERE source_match_id=%s",(first["match_id"],)),
            ("UPDATE match_participants p SET registration_id=(SELECT registration_id FROM match_participants WHERE match_id=p.match_id AND side=1) WHERE side=2 AND match_id=%s",(first["match_id"],)),
            ("UPDATE matches SET round_no=9 WHERE match_id=%s",(first["match_id"],)),
            ("INSERT INTO match_advancements(source_match_id,target_match_id,target_slot) VALUES(%s,%s,1)",(final["match_id"],first["match_id"])),
            ("UPDATE match_participants SET registration_id=9 WHERE side=1 AND match_id=%s",(first["match_id"],)),
            ("DELETE FROM match_advancements WHERE source_match_id=%s",(first["match_id"],)),
        ]:
            with self.subTest(statement=statement),self.assertRaises(psycopg.Error):
                self.t.conn.execute(statement,params)
        other_tournament = self.t.conn.execute(
            """INSERT INTO tournaments(game_id,organizer_id,name,capacity,registration_deadline,start_at,status)
               VALUES(1,2,'Other bracket',8,'2099-01-01','2099-01-02','open') RETURNING tournament_id"""
        ).fetchone()["tournament_id"]
        other_entry = self.t.conn.execute(
            """INSERT INTO tournament_registrations(tournament_id,team_id,status)
               VALUES(%s,1,'accepted') RETURNING registration_id""", (other_tournament,)
        ).fetchone()["registration_id"]
        for team in range(1,9):
            rid = other_entry if team==1 else self.t.conn.execute("INSERT INTO tournament_registrations(tournament_id,team_id,status) VALUES(%s,%s,'accepted') RETURNING registration_id",(other_tournament,team)).fetchone()['registration_id']
            self.t.conn.execute('INSERT INTO tournament_rosters SELECT %s,user_id FROM tournament_rosters WHERE registration_id=%s',(rid,team))
        with self.t.app.app_context(): generate_bracket(2,other_tournament)
        other_final=self.t.conn.execute('SELECT match_id FROM matches WHERE tournament_id=%s AND round_no=3',(other_tournament,)).fetchone()['match_id']
        with self.assertRaises(psycopg.Error):
            self.t.conn.execute("UPDATE match_participants SET registration_id=%s WHERE side=1 AND match_id=%s",
                                (other_entry,first["match_id"]))
        semi = next(row for row in self.matches() if row["round_no"] == 2 and row["tournament_id"]==1)
        with self.assertRaises(psycopg.Error):
            self.t.conn.execute("UPDATE match_advancements SET target_match_id=%s WHERE source_match_id=%s",
                                (other_final,semi["match_id"]))
