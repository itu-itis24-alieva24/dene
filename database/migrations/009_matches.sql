CREATE TABLE matches (
    match_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tournament_id INTEGER NOT NULL REFERENCES tournaments(tournament_id),
    round_no SMALLINT NOT NULL CHECK (round_no > 0),
    slot_no SMALLINT NOT NULL CHECK (slot_no > 0),
    participant1_id INTEGER,
    participant2_id INTEGER,
    scheduled_at TIMESTAMPTZ,
    status VARCHAR(12) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'in_progress', 'completed')),
    next_match_id INTEGER,
    next_slot SMALLINT,
    UNIQUE (tournament_id, round_no, slot_no),
    UNIQUE (tournament_id, match_id),
    UNIQUE (next_match_id, next_slot),
    FOREIGN KEY (tournament_id, participant1_id)
        REFERENCES tournament_registrations(tournament_id, registration_id),
    FOREIGN KEY (tournament_id, participant2_id)
        REFERENCES tournament_registrations(tournament_id, registration_id),
    FOREIGN KEY (tournament_id, next_match_id) REFERENCES matches(tournament_id, match_id),
    CHECK (participant1_id IS NULL OR participant2_id IS NULL OR participant1_id <> participant2_id),
    CHECK (next_match_id IS NULL OR next_match_id <> match_id),
    CHECK ((next_match_id IS NULL AND next_slot IS NULL)
           OR (next_match_id IS NOT NULL AND next_slot IS NOT NULL AND next_slot IN (1,2)))
);

CREATE FUNCTION validate_match_structure() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    team_capacity INTEGER;
    rounds INTEGER;
    target_round INTEGER;
    target_position INTEGER;
BEGIN
    SELECT capacity INTO team_capacity FROM tournaments WHERE tournament_id = NEW.tournament_id;
    rounds := CASE team_capacity WHEN 8 THEN 3 WHEN 16 THEN 4 WHEN 32 THEN 5 END;
    IF NEW.round_no > rounds OR NEW.slot_no > team_capacity / (2 ^ NEW.round_no) THEN
        RAISE EXCEPTION 'Invalid round or position' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.round_no = 1 AND (NEW.participant1_id IS NULL OR NEW.participant2_id IS NULL) THEN
        RAISE EXCEPTION 'First round requires two participants' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.round_no = rounds THEN
        IF NEW.next_match_id IS NOT NULL THEN
            RAISE EXCEPTION 'Final has no successor' USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT round_no, slot_no INTO target_round, target_position FROM matches
        WHERE tournament_id = NEW.tournament_id AND match_id = NEW.next_match_id;
        IF target_round IS NULL OR target_round <> NEW.round_no + 1
           OR target_position <> (NEW.slot_no + 1) / 2
           OR NEW.next_slot <> (CASE WHEN NEW.slot_no % 2 = 1 THEN 1 ELSE 2 END) THEN
            RAISE EXCEPTION 'Invalid successor' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF EXISTS (
        SELECT 1 FROM tournament_registrations r
        WHERE r.registration_id IN (NEW.participant1_id, NEW.participant2_id)
        AND (r.tournament_id <> NEW.tournament_id OR r.status <> 'accepted')
    ) THEN
        RAISE EXCEPTION 'Participant must be accepted in this tournament' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER matches_valid_structure BEFORE INSERT OR UPDATE OF tournament_id, round_no, slot_no,
participant1_id, participant2_id, next_match_id, next_slot ON matches
FOR EACH ROW EXECUTE FUNCTION validate_match_structure();
