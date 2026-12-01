from datetime import datetime

from flask import abort, flash, g, redirect, render_template, request, url_for

from joinforce.accounts.auth import valid_csrf
from joinforce.db import get_db
from joinforce.games.queries import list_games
from joinforce.tournaments import queries as tournaments
from joinforce.tournaments.routes import date_text, organizer_required
from joinforce.tournaments.services import LOCAL_ZONE, TournamentError, local_datetime_value
from . import bp, queries
from .services import generate_bracket, reset_bracket, save_schedule, start_match, record_result, change_result
from .presentation import round_title, schedule_context, annotate_matches

MATCH_LABELS = {"pending": "Bekliyor", "in_progress": "Sürüyor", "completed": "Tamamlandı"}


@bp.get('/compare')
def compare():
    games = list_games()
    games_by_id = {game['game_id']:game for game in games}
    def valid_id(raw):
        return raw.isascii() and raw.isdigit() and len(raw)<=10 and 0<int(raw)<=2147483647
    raw_game = request.args.get('game_id')
    error = None
    if raw_game is not None:
        game_id = int(raw_game) if valid_id(raw_game) else None
        if game_id not in games_by_id:
            error = 'Geçerli bir oyun seç.'
    else:
        # Preserve existing two-team links by inferring their first team's game.
        raw_a = request.args.get('team_a','')
        game_id = queries.comparison_game(int(raw_a)) if valid_id(raw_a) else None
        if game_id not in games_by_id:
            game_id = games[0]['game_id'] if games else None
    game = games_by_id.get(game_id)
    teams = queries.comparison_teams(game_id) if game else []
    by_id = {team['team_id']:team for team in teams}
    selected = {key:request.args.get(key,'') for key in ('team_a','team_b')}
    report = None
    a = b = None
    if error is None and not request.args.get('game_only') and any(key in request.args for key in selected):
        try:
            ids = []
            for key in selected:
                raw = selected[key]
                if not valid_id(raw):
                    raise TournamentError('Karşılaştırmak için iki geçerli takım seç.')
                ids.append(int(raw))
            a,b = (by_id.get(uid) for uid in ids)
            if not a or not b:
                raise TournamentError('Seçilen takımlar bu oyuna ait olmalı. Takımları yeniden seç.')
            if a['team_id']==b['team_id']:
                raise TournamentError('İki farklı takım seç.')
            if a['game_id']!=b['game_id']:
                raise TournamentError('Takımlar aynı oyuna ait olmalı.')
            report = queries.head_to_head(*ids)
            for match in report['meetings']:
                match['round_name'] = round_title(match['round_no'],match['capacity'].bit_length()-1)
                match['tournament_start'] = datetime.fromisoformat(match['tournament_start'])
                if match['scheduled_at']:
                    match['scheduled_at'] = datetime.fromisoformat(match['scheduled_at'])
        except TournamentError as exc:
            error = str(exc)
    return render_template('matches/compare.html',games=games,game=game,teams=teams,selected=selected,report=report,
                           team_a=a,team_b=b,error=error,date_text=date_text,
                           match_labels=MATCH_LABELS),400 if error else 200

def bracket_context(tournament_id):
    tournament = tournaments.find_tournament(tournament_id) if 0 < tournament_id <= 2147483647 else None
    if tournament is None:
        abort(404)
    owner = bool(g.user and g.user["role"] == "organizer"
                 and g.user["user_id"] == tournament["organizer_id"])
    if tournament["status"] == "draft" and not owner:
        abort(404)
    matches = annotate_matches(tournament, queries.tournament_matches(tournament_id))
    rounds = tournament["capacity"].bit_length()-1
    names = [round_title(i,rounds) for i in range(1,rounds+1)]
    contestants = {}
    data_matches = []
    grouped = []
    for round_no,title in enumerate(names,1):
        grouped.append({"name":title,"matches":[m for m in matches if m["round_no"] == round_no]})
    for match in matches:
        sides = []
        for side in (1,2):
            registration_id = match[f"participant{side}_id"]
            if registration_id:
                contestant_id = str(registration_id)
                contestants[contestant_id] = {"players":[{"title":match[f"team{side}_name"]}]}
                sides.append({"contestantId":contestant_id})
                if match['score1'] is not None:
                    sides[-1]['scores'] = [{'mainScore': match[f'score{side}']}]
                    sides[-1]['isWinner'] = registration_id == match['winner_registration_id']
            else:
                source_slot = (match["slot_no"]-1)*2+side
                sides.append({"title":f'{names[match["round_no"]-2]} {source_slot} kazananı'})
        data_matches.append({"roundIndex":match["round_no"]-1,"order":match["slot_no"]-1,
                             "sides":sides,"matchStatus":MATCH_LABELS[match["status"]],"matchId":match["match_id"]})
        if match['team1_id'] and match['team2_id']:
            data_matches[-1]['comparisonUrl'] = url_for('matches.compare',game_id=tournament['game_id'],
                                                       team_a=match['team1_id'],team_b=match['team2_id'])
    entries = queries.accepted_entries(get_db(),tournament_id) if owner and not matches else []
    # The editable form and its count must describe the same SELECT result.
    # A separate count could observe a concurrent acceptance/rejection.
    accepted_count = len(entries) if owner and not matches else tournaments.accepted_count(tournament_id)
    return dict(tournament=tournament,owner=owner,matches=matches,rounds=grouped,
                entries=entries,selected_order=request.form.getlist("registration_ids"),
                match_labels=MATCH_LABELS, champion=queries.champion(tournament_id),
                accepted_count=accepted_count,date_text=date_text,
                bracket_data={"rounds":[{"name":title} for title in names],
                              "matches":data_matches,"contestants":contestants})


@bp.get("/tournaments/<int:tournament_id>/bracket")
def bracket(tournament_id):
    return render_template("matches/bracket.html",**bracket_context(tournament_id))


@bp.post("/tournaments/<int:tournament_id>/bracket")
@organizer_required
def create_bracket(tournament_id):
    context = bracket_context(tournament_id)
    try:
        if not valid_csrf():
            raise TournamentError("Sayfayı yenileyip tekrar dene.")
        mode = request.form.get("pairing_mode", "auto")
        if mode not in {"auto", "manual"}:
            raise TournamentError("Geçerli bir eşleştirme yöntemi seç.")
        order = request.form.getlist("registration_ids") if mode == "manual" else None
        count = generate_bracket(g.user["user_id"],tournament_id,order)
    except PermissionError:
        abort(403)
    except LookupError:
        abort(404)
    except TournamentError as error:
        return render_template("matches/bracket.html",error=str(error),**context),400
    flash(f"Eleme ağacı oluşturuldu. {count} maç ve turnuva kadroları kilitlendi.","success")
    return redirect(url_for("matches.bracket",tournament_id=tournament_id),code=303)


@bp.route("/tournaments/<int:tournament_id>/bracket/reset", methods=["GET", "POST"])
@organizer_required
def reset(tournament_id):
    context = bracket_context(tournament_id)
    if not context["owner"]:
        abort(403)
    error = None
    if request.method == "POST":
        try:
            if not valid_csrf():
                raise TournamentError("Sayfayı yenileyip tekrar dene.")
            count = reset_bracket(g.user["user_id"], tournament_id, request.form.get("confirm"))
        except PermissionError:
            abort(403)
        except LookupError:
            abort(404)
        except TournamentError as exc:
            error = str(exc)
            context = bracket_context(tournament_id)
        else:
            flash(f"Eleme ağacı sıfırlandı. {count} maç kaldırıldı; başvurular ve kadrolar korundu. Turnuva başvurulara açık.", "success")
            return redirect(url_for("matches.bracket", tournament_id=tournament_id), code=303)
    can_reset = (context["tournament"]["status"] == "locked" and bool(context["matches"])
                 and not queries.bracket_has_results(get_db(), tournament_id)
                 and all(match["status"] == "pending" for match in context["matches"]))
    return render_template("matches/reset.html", can_reset=can_reset, error=error, **context), 400 if error else 200


@bp.get("/tournaments/<int:tournament_id>/schedule")
def schedule(tournament_id):
    context = bracket_context(tournament_id)
    context.update(schedule_context(context["tournament"], context["matches"]))
    return render_template("matches/schedule.html", **context)


@bp.route("/<int:match_id>/schedule", methods=["GET", "POST"])
@organizer_required
def edit_schedule(match_id):
    match = queries.find_match(match_id) if 0 < match_id <= 2147483647 else None
    if match is None:
        abort(404)
    tournament = tournaments.find_tournament(match["tournament_id"])
    if tournament["organizer_id"] != g.user["user_id"]:
        abort(403)
    value = local_datetime_value(match["scheduled_at"]) if match["scheduled_at"] else ""
    error = None
    if request.method == "POST":
        value = request.form.get("scheduled_at", "")
        try:
            if not valid_csrf():
                raise TournamentError("Sayfayı yenileyip tekrar dene.")
            save_schedule(g.user["user_id"], match_id, value)
        except PermissionError:
            abort(403)
        except LookupError:
            abort(404)
        except TournamentError as exc:
            error = str(exc)
        else:
            flash("Maç saati kaydedildi." if value.strip() else "Maç saati kaldırıldı.", "success")
            return redirect(url_for("matches.schedule", tournament_id=tournament["tournament_id"]), code=303)
    can_edit = tournament["status"] in {"locked", "ongoing"} and match["status"] == "pending"
    return render_template("matches/schedule_form.html", tournament=tournament, match=match, owner=True,
                           round_name=round_title(match["round_no"], tournament["capacity"].bit_length()-1),
                           start_value=local_datetime_value(tournament["start_at"]),
                           date_text=date_text, value=value, error=error, can_edit=can_edit), 400 if error else 200


def match_context(match_id):
    match = queries.find_match(match_id) if 0 < match_id <= 2147483647 else None
    if match is None:
        abort(404)
    tournament = tournaments.find_tournament(match["tournament_id"])
    owner = bool(g.user and g.user["role"] == "organizer"
                 and g.user["user_id"] == tournament["organizer_id"])
    if tournament["status"] == "draft" and not owner:
        abort(404)
    rows = annotate_matches(tournament, queries.tournament_matches(tournament["tournament_id"]))
    match = next(row for row in rows if row["match_id"] == match_id) | dict(match)
    target = next((row for row in rows if row["match_id"] == match["next_match_id"]), None)
    return dict(match=match, target=target, tournament=tournament, owner=owner, date_text=date_text,
                champion=queries.champion(tournament['tournament_id']),
                match_labels=MATCH_LABELS,
                round_name=round_title(match["round_no"], tournament["capacity"].bit_length()-1))


@bp.get("/<int:match_id>")
def detail(match_id):
    return render_template("matches/detail.html", **match_context(match_id))


@bp.post("/<int:match_id>/start")
@organizer_required
def start(match_id):
    context = match_context(match_id)
    if not context["owner"]:
        abort(403)
    try:
        if not valid_csrf():
            raise TournamentError("Sayfayı yenileyip tekrar dene.")
        start_match(g.user["user_id"], match_id)
    except PermissionError:
        abort(403)
    except LookupError:
        abort(404)
    except TournamentError as exc:
        return render_template("matches/detail.html", error=str(exc), **match_context(match_id)), 400
    flash("Maç başladı. Turnuva sürüyor.", "success")
    return redirect(url_for("matches.detail", match_id=match_id), code=303)


@bp.route('/<int:match_id>/result', methods=['GET', 'POST'])
@organizer_required
def result(match_id):
    context = match_context(match_id)
    if not context['owner']:
        abort(403)
    error = None
    values = {'score1': '', 'score2': ''}
    if request.method == 'POST':
        values = {key: request.form.get(key, '') for key in values}
        try:
            if not valid_csrf():
                raise TournamentError('Sayfayı yenileyip tekrar dene.')
            record_result(g.user['user_id'], match_id, request.form)
        except PermissionError:
            abort(403)
        except LookupError:
            abort(404)
        except TournamentError as exc:
            error = str(exc)
            context = match_context(match_id)
        else:
            flash('Sonuç kaydedildi. Kazanan ve turnuva durumu güncellendi.', 'success')
            return redirect(url_for('matches.detail', match_id=match_id), code=303)
    can_record = (context['tournament']['status'] == 'ongoing'
                  and context['match']['status'] == 'in_progress'
                  and context['match']['score1'] is None)
    return render_template('matches/result.html', **context, values=values, error=error,
                           can_record=can_record), 400 if error else 200


@bp.route('/<int:match_id>/result/change', methods=['GET', 'POST'])
@organizer_required
def modify_result(match_id):
    context = match_context(match_id)
    if not context['owner']:
        abort(403)
    error = None
    values = {key: context['match'][key] if context['match'][key] is not None else ''
              for key in ('score1', 'score2')}
    if request.method == 'POST':
        if request.form.get('action') == 'correct':
            values = {key: request.form.get(key, '') for key in values}
        try:
            if not valid_csrf():
                raise TournamentError('Sayfayı yenileyip tekrar dene.')
            change_result(g.user['user_id'], match_id, request.form)
        except PermissionError:
            abort(403)
        except LookupError:
            abort(404)
        except TournamentError as exc:
            error = str(exc)
            context = match_context(match_id)
        else:
            flash('Sonuç düzeltildi.' if request.form['action'] == 'correct' else
                  'Sonuç geri alındı. Maça yeniden skor girilebilir.', 'success')
            return redirect(url_for('matches.detail', match_id=match_id), code=303)
    match = context['match']
    target = queries.find_match(match['next_match_id']) if match['next_match_id'] else None
    can_change = (context['tournament']['status'] in {'ongoing', 'completed'}
                  and match['status'] == 'completed' and match['score1'] is not None
                  and (match['next_match_id'] is None or
                       (target and target['status'] == 'pending' and target['score1'] is None)))
    return render_template('matches/result_change.html', **context, values=values,
                           can_change=can_change, error=error), 400 if error else 200
