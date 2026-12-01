-- A single migrate() transaction includes checks, copying, DDL and version marker.
CREATE TEMP TABLE norm_before_matches ON COMMIT DROP AS SELECT * FROM matches;
CREATE TABLE match_participants (
 match_id INTEGER NOT NULL REFERENCES matches(match_id) ON DELETE CASCADE,
 side SMALLINT NOT NULL CHECK(side IN (1,2)),
 registration_id INTEGER NOT NULL REFERENCES tournament_registrations(registration_id),
 PRIMARY KEY(match_id,side), UNIQUE(match_id,registration_id)
);
CREATE INDEX match_participants_registration_idx ON match_participants(registration_id);
CREATE TABLE match_advancements (
 source_match_id INTEGER PRIMARY KEY REFERENCES matches(match_id) ON DELETE CASCADE,
 target_match_id INTEGER NOT NULL REFERENCES matches(match_id) DEFERRABLE INITIALLY DEFERRED,
 target_slot SMALLINT NOT NULL CHECK(target_slot IN(1,2)),
 UNIQUE(target_match_id,target_slot), CHECK(source_match_id<>target_match_id)
);
INSERT INTO match_participants SELECT match_id,1,participant1_id FROM matches WHERE participant1_id IS NOT NULL;
INSERT INTO match_participants SELECT match_id,2,participant2_id FROM matches WHERE participant2_id IS NOT NULL;
INSERT INTO match_advancements SELECT match_id,next_match_id,next_slot FROM matches WHERE next_match_id IS NOT NULL;
DROP TRIGGER matches_valid_structure ON matches;
DROP FUNCTION validate_match_structure();
ALTER TABLE matches DROP COLUMN participant1_id, DROP COLUMN participant2_id,
 DROP COLUMN next_match_id, DROP COLUMN next_slot;
ALTER TABLE matches DROP CONSTRAINT matches_tournament_id_match_id_key;
ALTER TABLE teams ADD CONSTRAINT teams_game_captain_key UNIQUE(game_id,captain_id);
CREATE VIEW match_details AS
 SELECT m.match_id,m.tournament_id,m.round_no,m.slot_no,p1.registration_id AS participant1_id,
 p2.registration_id AS participant2_id,m.scheduled_at,m.status,a.target_match_id AS next_match_id,
 a.target_slot AS next_slot FROM matches m
 LEFT JOIN match_participants p1 ON p1.match_id=m.match_id AND p1.side=1
 LEFT JOIN match_participants p2 ON p2.match_id=m.match_id AND p2.side=2
 LEFT JOIN match_advancements a ON a.source_match_id=m.match_id;
DO $$ BEGIN
 IF EXISTS((SELECT * FROM norm_before_matches EXCEPT SELECT * FROM match_details)
 UNION ALL (SELECT * FROM match_details EXCEPT SELECT * FROM norm_before_matches)) THEN
 RAISE EXCEPTION 'Normalization changed match content' USING ERRCODE='check_violation'; END IF;
END $$;
CREATE FUNCTION norm_validate_tournament(tid INTEGER) RETURNS void LANGUAGE plpgsql AS $$
DECLARE cap INTEGER; rounds INTEGER; n INTEGER;
BEGIN
 SELECT capacity INTO cap FROM tournaments WHERE tournament_id=tid FOR UPDATE;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT count(*) INTO n FROM matches WHERE tournament_id=tid;
 IF n=0 THEN RETURN; END IF;
 -- A physical no-op parent write also prevents snapshot-isolation write skew:
 -- concurrent graph writers with old RR snapshots must serialize or retry.
 UPDATE tournaments SET name=name WHERE tournament_id=tid;
 rounds:=CASE cap WHEN 8 THEN 3 WHEN 16 THEN 4 WHEN 32 THEN 5 END;
 IF n<>cap-1 OR EXISTS(SELECT 1 FROM matches m WHERE tournament_id=tid AND
 (round_no>rounds OR slot_no>cap/(2^round_no))) THEN
 RAISE EXCEPTION 'Incomplete bracket or invalid position' USING ERRCODE='check_violation'; END IF;
 IF EXISTS(SELECT 1 FROM matches m WHERE m.tournament_id=tid AND m.round_no=1 AND
 (SELECT count(*) FROM match_participants p WHERE p.match_id=m.match_id)<>2) THEN
 RAISE EXCEPTION 'First round requires two participants' USING ERRCODE='check_violation'; END IF;
 IF EXISTS(SELECT 1 FROM match_participants p JOIN matches m USING(match_id)
 JOIN tournament_registrations r USING(registration_id) WHERE m.tournament_id=tid AND
 (r.tournament_id<>m.tournament_id OR r.status<>'accepted')) THEN
 RAISE EXCEPTION 'Participant must be accepted in same tournament' USING ERRCODE='check_violation'; END IF;
 IF EXISTS(SELECT 1 FROM matches m LEFT JOIN match_advancements a ON a.source_match_id=m.match_id
 LEFT JOIN matches target ON target.match_id=a.target_match_id WHERE m.tournament_id=tid AND
 ((m.round_no=rounds AND a.source_match_id IS NOT NULL) OR
 (m.round_no<rounds AND (a.source_match_id IS NULL OR target.tournament_id<>tid OR
 target.round_no<>m.round_no+1 OR target.slot_no<>(m.slot_no+1)/2 OR
 a.target_slot<>CASE WHEN m.slot_no%2=1 THEN 1 ELSE 2 END)))) THEN
 RAISE EXCEPTION 'Invalid successor' USING ERRCODE='check_violation'; END IF;
 IF EXISTS(SELECT 1 FROM match_participants p JOIN matches m USING(match_id)
 WHERE m.tournament_id=tid GROUP BY m.round_no,p.registration_id HAVING count(*)>1) OR
 EXISTS(SELECT 1 FROM match_participants p JOIN matches m USING(match_id)
 JOIN tournament_rosters ro USING(registration_id) WHERE m.tournament_id=tid
 GROUP BY m.round_no,ro.user_id HAVING count(*)>1) THEN
 RAISE EXCEPTION 'Participant/player occurs twice in round' USING ERRCODE='check_violation'; END IF;
END $$;
CREATE FUNCTION norm_check_graph() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE tids INTEGER[]; ids INTEGER[]; t INTEGER;
BEGIN
 -- Status/schedule and ownership changes do not alter graph structure. In
 -- particular, a direct status writer must not acquire tournament locks at commit.
 IF TG_OP='UPDATE' THEN
  IF TG_TABLE_NAME='matches' THEN
   IF (NEW.tournament_id,NEW.round_no,NEW.slot_no) IS NOT DISTINCT FROM (OLD.tournament_id,OLD.round_no,OLD.slot_no) THEN RETURN NULL; END IF;
  ELSIF TG_TABLE_NAME='tournaments' THEN
   IF (NEW.tournament_id,NEW.capacity) IS NOT DISTINCT FROM (OLD.tournament_id,OLD.capacity) THEN RETURN NULL; END IF;
  ELSIF TG_TABLE_NAME='tournament_registrations' THEN
   IF (NEW.tournament_id,NEW.team_id,NEW.status) IS NOT DISTINCT FROM (OLD.tournament_id,OLD.team_id,OLD.status) THEN RETURN NULL; END IF;
  END IF;
 END IF;
 IF TG_TABLE_NAME IN ('matches','tournaments','tournament_registrations') THEN
  IF TG_OP='INSERT' THEN tids:=ARRAY[NEW.tournament_id];
  ELSIF TG_OP='DELETE' THEN tids:=ARRAY[OLD.tournament_id];
  ELSE tids:=ARRAY[OLD.tournament_id,NEW.tournament_id]; END IF;
 ELSE
  IF TG_TABLE_NAME='tournament_rosters' THEN
   IF TG_OP='INSERT' THEN ids:=ARRAY[NEW.registration_id];
   ELSIF TG_OP='DELETE' THEN ids:=ARRAY[OLD.registration_id];
   ELSE ids:=ARRAY[OLD.registration_id,NEW.registration_id]; END IF;
   SELECT array_agg(DISTINCT tournament_id ORDER BY tournament_id) INTO tids FROM tournament_registrations WHERE registration_id=ANY(ids);
  ELSIF TG_TABLE_NAME='match_participants' THEN
   IF TG_OP='INSERT' THEN ids:=ARRAY[NEW.match_id];
   ELSIF TG_OP='DELETE' THEN ids:=ARRAY[OLD.match_id]; ELSE ids:=ARRAY[OLD.match_id,NEW.match_id]; END IF;
  ELSE
   IF TG_OP='INSERT' THEN ids:=ARRAY[NEW.source_match_id,NEW.target_match_id];
   ELSIF TG_OP='DELETE' THEN ids:=ARRAY[OLD.source_match_id,OLD.target_match_id];
   ELSE ids:=ARRAY[OLD.source_match_id,OLD.target_match_id,NEW.source_match_id,NEW.target_match_id]; END IF;
  END IF;
  IF TG_TABLE_NAME<>'tournament_rosters' THEN
   SELECT array_agg(DISTINCT tournament_id ORDER BY tournament_id) INTO tids FROM matches WHERE match_id=ANY(ids);
  END IF;
 END IF;
 FOR t IN SELECT DISTINCT x FROM unnest(tids) x WHERE x IS NOT NULL ORDER BY x LOOP
  PERFORM norm_validate_tournament(t);
 END LOOP;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER matches_graph AFTER INSERT OR UPDATE OR DELETE ON matches DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION norm_check_graph();
CREATE CONSTRAINT TRIGGER participants_graph AFTER INSERT OR UPDATE OR DELETE ON match_participants DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION norm_check_graph();
CREATE CONSTRAINT TRIGGER advancements_graph AFTER INSERT OR UPDATE OR DELETE ON match_advancements DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION norm_check_graph();
CREATE CONSTRAINT TRIGGER tournaments_graph AFTER UPDATE ON tournaments DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION norm_check_graph();
CREATE CONSTRAINT TRIGGER rosters_graph AFTER INSERT OR UPDATE OR DELETE ON tournament_rosters DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION norm_check_graph();
CREATE CONSTRAINT TRIGGER registrations_graph AFTER UPDATE ON tournament_registrations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION norm_check_graph();
DO $$ DECLARE t INTEGER; BEGIN FOR t IN SELECT DISTINCT tournament_id FROM matches ORDER BY tournament_id LOOP PERFORM norm_validate_tournament(t); END LOOP; END $$;
