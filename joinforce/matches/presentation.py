"""Shared schedule summaries for tournament and bracket pages."""

from . import queries


def round_title(round_no, rounds):
    remaining = rounds-round_no
    return {0: "Final", 1: "Yarı final", 2: "Çeyrek final"}.get(remaining, f"Son {2**(remaining+1)}")


def schedule_context(tournament, matches=None):
    if matches is None:
        matches = queries.tournament_matches(tournament["tournament_id"])
    rounds = tournament["capacity"].bit_length()-1
    rows = annotate_matches(tournament, [dict(match) for match in matches])
    ready = [match for match in rows if match["status"] == "pending"
             and match["participant1_id"] is not None and match["participant2_id"] is not None]
    # Scheduled ready matches first, then unscheduled matches in bracket order.
    ready.sort(key=lambda match: (match["scheduled_at"] is None,
                                 match["scheduled_at"], match["round_no"], match["slot_no"]))
    return {"schedule_matches": rows, "next_match": ready[0] if ready else None,
            "champion": queries.champion(tournament['tournament_id'])}


def annotate_matches(tournament, matches):
    rounds = tournament['capacity'].bit_length()-1
    by_id = {m['match_id']: m for m in matches}
    for match in matches:
        match['round_name'] = round_title(match['round_no'], rounds)
        match['label'] = f"{match['round_name']} {match['slot_no']}"
        sources = sorted((m for m in matches if m['next_match_id'] == match['match_id']), key=lambda m: m['next_slot'])
        match['sources'] = sources
        for side in (1, 2):
            source = next((m for m in sources if m['next_slot'] == side), None)
            match[f'side{side}_label'] = match[f'team{side}_name'] or (f"{round_title(source['round_no'], rounds)} {source['slot_no']} kazananı" if source else 'Katılımcı bekleniyor')
        target = by_id.get(match['next_match_id'])
        match['target_label'] = f"{round_title(target['round_no'], rounds)} {target['slot_no']}" if target else None
        match['can_start_ui'] = bool(match['participant1_id'] and match['participant2_id'] and all(m['status'] == 'completed' for m in sources))
    return matches
