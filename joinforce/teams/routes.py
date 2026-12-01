import re

from flask import abort, flash, g, redirect, render_template, request, url_for

from joinforce.accounts.auth import login_required, valid_csrf
from joinforce.games.queries import list_games
from . import bp, queries
from .services import TeamError, create_team, manage_team


def get_team(team_id):
    team = queries.find_team(team_id) if team_id <= 2147483647 else None
    if team is None:
        abort(404)
    return team


@bp.get("")
def index():
    return render_template("teams/index.html", teams=queries.list_teams())


@bp.get("/<int:team_id>")
def detail(team_id):
    team = get_team(team_id)
    return render_template("teams/detail.html", team=team, members=queries.active_members(team_id))


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    name = request.form.get("name", "")
    game_id = request.form.get("game_id", "")
    error = None
    if request.method == "POST":
        try:
            if not valid_csrf():
                raise TeamError("Sayfayı yenileyip tekrar dene.")
            if not re.fullmatch(r"[0-9]{1,10}", game_id) or not 0 < int(game_id) <= 2147483647:
                raise TeamError("Geçerli bir oyun seç.")
            team_id = create_team(g.user["user_id"], int(game_id), request.form)
        except TeamError as exc:
            error = str(exc)
        except PermissionError:
            abort(403)
        else:
            flash("Takım kuruldu. Kaptan olarak kadroya eklendin.")
            return redirect(url_for("teams.detail", team_id=team_id), code=303)
    return render_template("teams/form.html", games=list_games(), name=name,
                           selected_game=game_id, error=error), 400 if error else 200


def change_team(team_id, *, delete=False):
    team = get_team(team_id)
    if team["captain_id"] != g.user["user_id"]:
        abort(403)
    name = request.form.get("name", team["name"])
    error = None
    if request.method == "POST":
        try:
            if not valid_csrf():
                raise TeamError("Sayfayı yenileyip tekrar dene.")
            manage_team(g.user["user_id"], team_id, request.form, delete=delete)
        except LookupError:
            abort(404)
        except PermissionError:
            abort(403)
        except TeamError as exc:
            error = str(exc)
        else:
            if delete:
                flash("Takım silindi.")
                return redirect(url_for("teams.index"), code=303)
            flash("Takım adı güncellendi.")
            return redirect(url_for("teams.detail", team_id=team_id), code=303)
    return render_template("teams/form.html", team=team, name=name, delete=delete,
                           error=error), 400 if error else 200


@bp.route("/<int:team_id>/edit", methods=["GET", "POST"])
@login_required
def edit(team_id):
    return change_team(team_id)


@bp.route("/<int:team_id>/delete", methods=["GET", "POST"])
@login_required
def delete(team_id):
    return change_team(team_id, delete=True)


@bp.get("/mine")
@login_required
def mine():
    return render_template("teams/index.html", teams=queries.my_teams(g.user["user_id"]), own=True)


@bp.post("/<int:team_id>/members/<int:member_id>/leave")
@login_required
def leave_member(team_id, member_id):
    from .services import end_membership

    team = get_team(team_id)
    if member_id > 2147483647:
        abort(404)
    try:
        if not valid_csrf():
            raise TeamError("Sayfayı yenileyip tekrar dene.")
        affected = end_membership(g.user["user_id"], team_id, member_id)
    except LookupError:
        abort(404)
    except PermissionError:
        abort(403)
    except TeamError as exc:
        return render_template(
            "teams/detail.html", team=team, members=queries.active_members(team_id),
            error=str(exc),
        ), 400
    flash("Takımdan ayrıldın." if member_id == g.user["user_id"] else "Oyuncu takımdan çıkarıldı.")
    if affected:
        flash(f"Üyelik değişikliği nedeniyle {len(affected)} turnuva başvurusu yeniden onay bekliyor.")
    return redirect(url_for("teams.detail", team_id=team_id), code=303)


@bp.route("/<int:team_id>/captain", methods=["GET", "POST"])
@login_required
def captain(team_id):
    from .services import transfer_captain

    team = get_team(team_id)
    if g.user["user_id"] != team["captain_id"]:
        if g.user["role"] != "admin" or team["captain_active"]:
            abort(403)
    error = None
    if request.method == "POST":
        try:
            if not valid_csrf():
                raise TeamError("Sayfayı yenileyip tekrar dene.")
            target_id = request.form.get("target_id", type=int)
            if target_id is None or not 0 < target_id <= 2147483647:
                raise TeamError("Geçerli bir takım arkadaşı seç.")
            transfer_captain(g.user["user_id"], team_id, target_id)
        except LookupError:
            abort(404)
        except PermissionError:
            abort(403)
        except TeamError as exc:
            error = str(exc)
        else:
            flash("Kaptanlık devredildi.")
            return redirect(url_for("teams.detail", team_id=team_id), code=303)
    return render_template(
        "teams/captain.html", team=team,
        candidates=queries.eligible_captains(team_id), error=error,
    ), 400 if error else 200
