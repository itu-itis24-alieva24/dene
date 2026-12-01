CREATE TABLE teams (
    team_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(game_id),
    captain_id INTEGER NOT NULL REFERENCES users(user_id),
    name VARCHAR(80) NOT NULL CHECK (btrim(name) <> ''),
    UNIQUE (game_id, name)
);

CREATE TABLE team_members (
    membership_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    team_id INTEGER NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(user_id),
    status VARCHAR(12) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'rejected', 'left')),
    UNIQUE (team_id, user_id)
);

CREATE INDEX teams_captain_idx ON teams (captain_id);
CREATE INDEX team_members_user_idx ON team_members (user_id);

CREATE FUNCTION prevent_team_game_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.game_id IS DISTINCT FROM OLD.game_id THEN
        RAISE EXCEPTION 'Team game cannot change' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER teams_fixed_game BEFORE UPDATE OF game_id ON teams
FOR EACH ROW EXECUTE FUNCTION prevent_team_game_change();
