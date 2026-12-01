from psycopg.errors import ForeignKeyViolation, UniqueViolation

from joinforce.accounts.queries import lock_account
from joinforce.db import get_db
from joinforce.games.queries import lock_game
from . import queries


class TeamError(ValueError):
    pass


def team_name(form):
    name = form.get("name", "").strip()
    if not 1 <= len(name) <= 80 or "\0" in name:
        raise TeamError("Takım adı 1–80 karakter olmalı.")
    return name


def require_active(conn, user_id):
    user = lock_account(conn, user_id)
    if not user or not user["is_active"]:
        raise PermissionError


def create_team(user_id, game_id, form):
    name = team_name(form)
    conn = get_db()
    try:
        with conn.transaction():
            # Serialize active membership changes for this player.
            require_active(conn, user_id)
            if lock_game(conn, game_id) is None:
                raise TeamError("Geçerli bir oyun seç.")
            if queries.active_team_in_game(conn, user_id, game_id):
                raise TeamError("Bu oyunda zaten aktif bir takımın var.")
            team_id = queries.insert_team(conn, game_id, user_id, name)
            queries.insert_captain_member(conn, team_id, user_id)
    except UniqueViolation as error:
        if error.diag.constraint_name != "teams_game_id_name_key":
            raise
        raise TeamError("Bu oyunda bu takım adı zaten kullanılıyor.") from None
    return team_id


def manage_team(user_id, team_id, form, *, delete=False):
    name = None if delete else team_name(form)
    if delete and form.get("confirm") != "yes":
        raise TeamError("Takımı silmek için onay kutusunu işaretle.")
    conn = get_db()
    try:
        with conn.transaction():
            require_active(conn, user_id)
            team = queries.lock_team(conn, team_id)
            if team is None:
                raise LookupError
            if team["captain_id"] != user_id:
                raise PermissionError
            if delete:
                queries.delete_team(conn, team_id)
            else:
                queries.rename_team(conn, team_id, name)
    except UniqueViolation:
        raise TeamError("Bu oyunda bu takım adı zaten kullanılıyor.") from None
    except ForeignKeyViolation:
        raise TeamError("Bağlantılı kayıtları olan takım silinemez.") from None


def respond_to_invitation(user_id, membership_id, action):
    status = {"accept": "active", "reject": "rejected"}.get(action)
    if status is None:
        raise TeamError("Geçerli bir davet yanıtı seç.")

    conn = get_db()
    with conn.transaction():
        # Team creation and invitation acceptance serialize on the same user row.
        require_active(conn, user_id)
        invitation = queries.pending_invitation(conn, membership_id, user_id)
        if invitation is None:
            raise LookupError
        if status == "active" and queries.active_team_in_game(conn, user_id, invitation["game_id"]):
            raise TeamError("Bu oyunda zaten aktif bir takımın var. Daveti kabul edemezsin.")
        queries.set_invitation_status(conn, membership_id, status)


def end_membership(actor_id, team_id, member_id):
    from joinforce.accounts.queries import lock_managed_accounts

    conn = get_db()
    with conn.transaction():
        accounts = {
            row["user_id"]: row
            for row in lock_managed_accounts(conn, actor_id, member_id)
        }
        if not accounts.get(actor_id, {}).get("is_active"):
            raise PermissionError
        team = queries.lock_team(conn, team_id)
        if team is None:
            raise LookupError
        if actor_id != member_id and team["captain_id"] != actor_id:
            raise PermissionError
        if member_id == team["captain_id"]:
            raise TeamError("Kaptan takımdan ayrılamaz veya çıkarılamaz. Önce kaptanlığı devretmelisin.")
        membership = queries.lock_membership(conn, team_id, member_id)
        if membership is None or membership["status"] != "active":
            raise TeamError("Oyuncu takımın aktif üyesi değil.")
        queries.leave_membership(conn, membership["membership_id"])
        from joinforce.tournaments.queries import invalidate_player_entries
        return invalidate_player_entries(conn, member_id, team_id)


def transfer_captain(actor_id, team_id, target_id):
    conn = get_db()
    with conn.transaction():
        initial = queries.find_team(team_id)
        if initial is None:
            raise LookupError
        old_id = initial["captain_id"]
        accounts = {
            row["user_id"]: row for row in
            queries.lock_captain_accounts(conn, [actor_id, old_id, target_id])
        }
        team = queries.lock_team(conn, team_id)
        if team is None:
            raise LookupError
        if team["captain_id"] != old_id:
            raise TeamError("Kaptan değişti. Sayfayı yenileyip tekrar dene.")
        actor = accounts.get(actor_id)
        if not actor or not actor["is_active"]:
            raise PermissionError
        if actor_id != old_id:
            if actor["role"] != "admin" or accounts[old_id]["is_active"]:
                raise PermissionError
        target = accounts.get(target_id)
        membership = queries.lock_membership(conn, team_id, target_id)
        if target_id == old_id or not target or not target["is_active"] or not membership or membership["status"] != "active":
            raise TeamError("Hesabı etkin ve takım üyeliği aktif bir takım arkadaşı seç.")
        queries.set_captain(conn, team_id, target_id)
