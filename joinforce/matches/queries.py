from joinforce.db import get_db

MATCH_SELECT = """SELECT m.*, t1.name AS team1_name, t2.name AS team2_name,
    r1.team_id AS team1_id,r2.team_id AS team2_id,
    mr.score1, mr.score2, mr.winner_registration_id, mr.recorded_at, mr.recorded_by,
    p.display_name AS recorder_name
    FROM match_details m
    LEFT JOIN tournament_registrations r1 ON r1.registration_id=m.participant1_id
    LEFT JOIN teams t1 ON t1.team_id=r1.team_id
    LEFT JOIN tournament_registrations r2 ON r2.registration_id=m.participant2_id
    LEFT JOIN teams t2 ON t2.team_id=r2.team_id
    LEFT JOIN match_results mr ON mr.match_id=m.match_id
    LEFT JOIN player_profiles p ON p.user_id=mr.recorded_by"""

def accepted_entries(conn, tournament_id):
    return conn.execute(
        """SELECT r.registration_id, r.team_id, t.game_id, t.name FROM tournament_registrations r
           JOIN teams t USING(team_id) WHERE r.tournament_id=%s AND r.status='accepted'
           ORDER BY r.registration_id""",
        (tournament_id,),
    ).fetchall()


def roster_ids(conn, tournament_id):
    return conn.execute(
        """SELECT ro.registration_id, ro.user_id FROM tournament_rosters ro
           JOIN tournament_registrations r USING(registration_id)
           WHERE r.tournament_id=%s AND r.status='accepted'
           ORDER BY ro.registration_id,ro.user_id""",
        (tournament_id,),
    ).fetchall()


def lock_teams(conn, team_ids):
    return conn.execute(
        "SELECT team_id FROM teams WHERE team_id=ANY(%s) ORDER BY team_id FOR UPDATE",
        (team_ids,),
    ).fetchall()


def has_matches(conn, tournament_id):
    return conn.execute("SELECT 1 FROM match_details WHERE tournament_id=%s LIMIT 1",(tournament_id,)).fetchone()


def insert_match(conn, tournament_id, round_no, slot_no, sides, next_id, next_slot):
    match_id = conn.execute(
        "INSERT INTO matches(tournament_id,round_no,slot_no) VALUES(%s,%s,%s) RETURNING match_id",
        (tournament_id,round_no,slot_no),
    ).fetchone()['match_id']
    for side, registration in enumerate(sides,1):
        if registration is not None:
            conn.execute('INSERT INTO match_participants VALUES(%s,%s,%s)',(match_id,side,registration))
    if next_id is not None:
        conn.execute('INSERT INTO match_advancements VALUES(%s,%s,%s)',(match_id,next_id,next_slot))
    return match_id


def lock_bracket(conn, tournament_id):
    conn.execute("UPDATE tournaments SET status='locked' WHERE tournament_id=%s",(tournament_id,))


def tournament_matches(tournament_id):
    return get_db().execute(
        MATCH_SELECT + " WHERE m.tournament_id=%s ORDER BY m.round_no,m.slot_no",
        (tournament_id,),
    ).fetchall()


def registration_has_matches(conn, registration_id):
    return conn.execute(
        "SELECT 1 FROM match_details WHERE participant1_id=%s OR participant2_id=%s LIMIT 1",
        (registration_id,registration_id),
    ).fetchone()


def lock_matches(conn, tournament_id):
    return conn.execute(
        "SELECT match_id,status FROM matches WHERE tournament_id=%s ORDER BY match_id FOR UPDATE",
        (tournament_id,),
    ).fetchall()


def delete_bracket(conn, tournament_id):
    # One statement removes sources and successors together, satisfying the self FK.
    return conn.execute("DELETE FROM matches WHERE tournament_id=%s", (tournament_id,)).rowcount


def reopen_tournament(conn, tournament_id):
    conn.execute("UPDATE tournaments SET status='open' WHERE tournament_id=%s", (tournament_id,))


def find_match(match_id):
    return get_db().execute(MATCH_SELECT + " WHERE m.match_id=%s", (match_id,)).fetchone()


def lock_match(conn, tournament_id, match_id):
    return conn.execute(
        "SELECT d.* FROM matches m JOIN match_details d USING(match_id) WHERE m.tournament_id=%s AND m.match_id=%s FOR UPDATE OF m",
        (tournament_id, match_id),
    ).fetchone()


def update_schedule(conn, match_id, scheduled_at):
    conn.execute("UPDATE matches SET scheduled_at=%s WHERE match_id=%s", (scheduled_at, match_id))


def predecessors(conn, tournament_id, match_id):
    return conn.execute(
        "SELECT match_id,status FROM match_details WHERE tournament_id=%s AND next_match_id=%s ORDER BY match_id",
        (tournament_id, match_id),
    ).fetchall()


def accepted_participants(conn, tournament_id, participant_ids):
    return conn.execute(
        """SELECT registration_id FROM tournament_registrations
           WHERE tournament_id=%s AND registration_id=ANY(%s) AND status='accepted'""",
        (tournament_id, participant_ids),
    ).fetchall()


def mark_started(conn, match_id):
    conn.execute("UPDATE matches SET status='in_progress' WHERE match_id=%s", (match_id,))


def mark_tournament_ongoing(conn, tournament_id):
    conn.execute("UPDATE tournaments SET status='ongoing' WHERE tournament_id=%s", (tournament_id,))


def has_result(conn, match_id):
    return conn.execute('SELECT 1 FROM match_results WHERE match_id=%s', (match_id,)).fetchone()


def bracket_has_results(conn, tournament_id):
    return conn.execute(
        'SELECT 1 FROM match_results r JOIN match_details m USING(match_id) WHERE m.tournament_id=%s LIMIT 1',
        (tournament_id,),
    ).fetchone()


def insert_result(conn, match_id, score1, score2, winner_id, actor_id):
    conn.execute(
        """INSERT INTO match_results(match_id,score1,score2,winner_registration_id,recorded_by)
           VALUES(%s,%s,%s,%s,%s)""", (match_id,score1,score2,winner_id,actor_id),
    )


def mark_completed(conn, match_id):
    conn.execute("UPDATE matches SET status='completed' WHERE match_id=%s", (match_id,))


def advance_winner(conn, match_id, slot, winner_id):
    if slot not in (1,2):
        raise ValueError('Invalid side')
    if winner_id is None:
        conn.execute('DELETE FROM match_participants WHERE match_id=%s AND side=%s',(match_id,slot))
    else:
        conn.execute('INSERT INTO match_participants VALUES(%s,%s,%s) ON CONFLICT(match_id,side) DO UPDATE SET registration_id=EXCLUDED.registration_id',(match_id,slot,winner_id))


def complete_tournament(conn, tournament_id):
    conn.execute("UPDATE tournaments SET status='completed' WHERE tournament_id=%s", (tournament_id,))


def champion(tournament_id):
    return get_db().execute(
        """SELECT t.team_id,t.name AS team_name,r.winner_registration_id,m.match_id
           FROM tournaments tour JOIN match_details m USING(tournament_id)
           JOIN match_results r USING(match_id)
           JOIN tournament_registrations reg ON reg.registration_id=r.winner_registration_id
           JOIN teams t ON t.team_id=reg.team_id
           WHERE tour.tournament_id=%s AND tour.status='completed'
             AND m.status='completed' AND m.next_match_id IS NULL""", (tournament_id,),
    ).fetchone()


def lock_result(conn, match_id):
    return conn.execute('SELECT * FROM match_results WHERE match_id=%s FOR UPDATE', (match_id,)).fetchone()


def update_result(conn, match_id, score1, score2, winner_id, actor_id):
    conn.execute(
        """UPDATE match_results SET score1=%s,score2=%s,winner_registration_id=%s,
           recorded_by=%s,recorded_at=CURRENT_TIMESTAMP WHERE match_id=%s""",
        (score1,score2,winner_id,actor_id,match_id),
    )


def delete_result(conn, match_id):
    conn.execute('DELETE FROM match_results WHERE match_id=%s', (match_id,))


def comparison_game(team_id):
    row = get_db().execute('SELECT game_id FROM teams WHERE team_id=%s',(team_id,)).fetchone()
    return row['game_id'] if row else None


def comparison_teams(game_id):
    return get_db().execute(
        'SELECT t.team_id,t.name,t.game_id,g.name AS game_name FROM teams t JOIN games g USING(game_id) WHERE t.game_id=%s ORDER BY t.name,t.team_id',
        (game_id,),
    ).fetchall()


def head_to_head(team_a, team_b):
    """Q-05: both slot orientations, retaining scheduled/resultless meetings."""
    return get_db().execute(
        """WITH meetings AS (
               SELECT m.match_id,m.round_no,m.slot_no,m.status,m.scheduled_at,t.tournament_id,
                      t.name AS tournament_name,t.start_at AS tournament_start,t.capacity,
                      a.team_id AS team1_id,b.team_id AS team2_id,
                      ta.name AS team1_name,tb.name AS team2_name,r.score1,r.score2,
                      winner.team_id AS winner_team_id,
                      CASE WHEN m.status='completed' AND r.match_id IS NOT NULL THEN true ELSE false END AS confirmed
               FROM match_details m JOIN tournaments t USING(tournament_id)
               JOIN tournament_registrations a ON a.registration_id=m.participant1_id
               JOIN tournament_registrations b ON b.registration_id=m.participant2_id
               JOIN teams ta ON ta.team_id=a.team_id JOIN teams tb ON tb.team_id=b.team_id
               LEFT JOIN match_results r USING(match_id)
               LEFT JOIN tournament_registrations winner ON winner.registration_id=r.winner_registration_id
               WHERE t.status IN ('open','locked','ongoing','completed')
                 AND ((a.team_id=%s AND b.team_id=%s) OR (a.team_id=%s AND b.team_id=%s))
           )
           SELECT count(*) AS meeting_count,count(*) FILTER (WHERE confirmed) AS played_count,
                  count(*) FILTER (WHERE confirmed AND winner_team_id=%s) AS wins_a,
                  count(*) FILTER (WHERE confirmed AND winner_team_id=%s) AS wins_b,
                  coalesce(jsonb_agg(to_jsonb(meetings) ORDER BY coalesce(scheduled_at,tournament_start) DESC,
                                    tournament_id DESC,round_no,slot_no) FILTER (WHERE match_id IS NOT NULL),
                           '[]'::jsonb) AS meetings
           FROM meetings""",
        (team_a,team_b,team_b,team_a,team_a,team_b),
    ).fetchone()
