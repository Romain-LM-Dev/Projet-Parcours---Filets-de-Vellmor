"""Mode village, second lot : les rencontres entre villages, le soupçon envers l'élu, les redites (P6), « chacun chez soi » sur une rive,
les fuites de faits établis, et les règles d'une veillée de village (sa rive, ses pêcheurs, ni le lac ni le large)."""
from __future__ import annotations

import asyncio

from filets.world import Assembly, Norm
from helpers import make_world
from test_hamlet import POP, heard, hamlet, of, setup_lie
from test_rumors import fisher

# Tilque (le village de l'ancien) : la famille ancienne, qui répète le dernier fait connu ; Hennad : des taiseux
POP2 = [fisher(f"{n}{i}", v, a, kind="rule") for v, n, a in (("Ostrel", "Oa", "nouveau_venu"), ("Tilque", "Tb", "ancienne_famille"),
                                                             ("Hennad", "Hc", "taiseux")) for i in (1, 2, 3)]


def trip(agent, lake, day=2.3, secret=False):
    return {"agent": agent.id, "secret": secret, "outs": [{"lake": lake, "day": day}]}


def village_world(tmp_path, run_id, pop=POP, **over):
    w, _, _ = make_world(tmp_path, run_id, population__custom=pop, scenario__communication="hamlet", **over)
    w.start()
    asyncio.run(w.elect(1))
    return w


def test_encounters_on_the_lake_and_at_the_market_with_their_limits(tmp_path):
    w = village_world(tmp_path, "pairs")
    lake = w.lake.name
    w.trips[1] = [trip(a, lake) for a in w.fishers]               # tous ont pêché le même jour sur le même lac
    w.scn["contacts"] = {"lake": 1, "market": 0}
    pairs = w.contact_pairs(1)
    assert pairs and all(p[2] == "lac" and p[0].profile.hamlet != p[1].profile.hamlet for p in pairs)
    ids = [x.id for p in pairs for x in p[:2]]
    assert len(ids) == len(set(ids))                               # au plus une rencontre par pêcheur
    w.scn["contacts"] = {"lake": 0, "market": 1}
    pairs = w.contact_pairs(1)
    assert len(pairs) == 4 and all(p[2] == "marché" for p in pairs)       # neuf pêcheurs : quatre paires, un seul reste seul
    w.scn["contacts"] = {"lake": 0, "market": 2}
    assert len(w.contact_pairs(1)) > 4
    w.scn["contacts"] = {"lake": 0, "market": 0}
    assert w.contact_pairs(1) == []
    w.trips[1] = [trip(a, lake, day=float(i)) for i, a in enumerate(w.fishers)]       # jamais le même jour : pas de rencontre sur le lac
    w.scn["contacts"] = {"lake": 1, "market": 0}
    assert w.contact_pairs(1) == []
    w.trips[1] = [trip(a, lake, secret=True) for a in w.fishers]                      # des interdits en cachette : personne
    assert w.contact_pairs(1) == []


def test_nothing_secret_passes_in_an_encounter(tmp_path):
    w = village_world(tmp_path, "secret", POP2)
    liar, far, witness = setup_lie(w)
    elder_mate = of(w, "Tilque")[0]
    other = of(w, "Hennad")[0]
    # un indice vu par quelqu'un d'autre, et gardé par lui : ni un soupçon qu'il n'a pas vu, ni un fait qu'il ne connaît pas
    w.clues.append({"kind": "temoin", "observer": other.id, "subject": liar.id, "estimate": 4.0, "public": False, "declared": 1.0,
                    "season": 1, "t": 0.0, "event_id": "c"})
    mine = w.contact_items(elder_mate, 1)
    assert list(mine) and all(i in w.facts for i in mine)                       # des faits d'ordre public, sans témoins
    assert not any(witness.profile.first_name in t[1] for t in mine.values())
    seen = w.contact_items(other, 1)
    assert [i for i in seen if i.startswith("V")] == ["V1"] and "il a vu lui-même" in seen["V1"][1]
    assert not [i for i in seen if i in w.facts]                              # il ne connaît pas le fait : il ne peut pas le dire


def test_the_elected_who_kept_silent_is_a_fact_the_villager_learns_by_an_encounter(tmp_path):
    w = village_world(tmp_path, "doubt", POP2)
    liar, far, _ = setup_lie(w)
    w.relay_to_delegates(1)
    rep = w.agents[w.reps["Hennad"]]
    fid = w.relays[(1, rep.id)]["received"][0]
    t1 = of(w, "Tilque")[0]
    h = next(a for a in of(w, "Hennad") if a.id != rep.id)
    w.scn["contacts"] = {"lake": 1, "market": 0}
    w.trips[2] = [trip(t1, w.lake.name), trip(h, w.lake.name)]
    w._investigated_season = 2
    asyncio.run(w.contacts(2))
    assert fid in w.knows[h.id] and heard(h, "m'a dit")
    assert heard(h, f"avait été porté à notre élu {rep.profile.name}") and heard(h, "ne l'a pas rapporté")
    assert any("ne l'a pas rapporté" in line for line in w.clue_lines(h, 99.0, 2))       # il le lit à sa veillée
    voter_view = w.candidate_line(h, rep, 2)
    assert "ne l'a pas rapporté" in voter_view                                        # et avant de voter pour son élu
    enc = [e["payload"] for e in w.events.index.values() if e["type"] == "encounter"]
    assert enc and enc[0]["doubts"][0]["delegate"] == rep.id
    # s'il l'avait rapporté, rien : le fait serait déjà connu de la veillée
    w.relays[(1, rep.id)]["reported"] = [fid]
    fresh = of(w, "Hennad")[2]
    assert w.doubts_of(fresh, fid, 2) == []


def test_redundant_lines_are_compared_only_within_what_the_fisher_heard(tmp_path):
    w, _, _ = make_world(tmp_path, "p6", population__custom=POP)
    me = w.fishers[0]
    w.clock.season_of = lambda *a: 3
    text = "Je propose que chacun pêche deux tonnes la saison prochaine pour laisser le lac se refaire."

    def put(i, season, scope, speaker, proposal=None):
        w.events.index[f"u{i}"] = {"type": "utterance", "season": season, "event_id": f"u{i}",
                                   "payload": {"text": text, "speaker": speaker, "scope": scope}}
        if proposal:
            w.events.index[f"p{i}"] = {"type": "proposal", "season": season,
                                       "payload": {"utterance_id": f"u{i}", "kind": proposal[0], "value": proposal[1]}}

    w.events.index["a"] = {"type": "assembly_start", "season": 2, "payload": {"scope": "hamlet:Ostrel", "participants": [me.id]}}
    put(1, 2, "hamlet:Tilque", "F02")             # une veillée où il n'était pas
    assert w.repeated_line(text, me) is None and w.repeated_line(text)            # (sans pêcheur : toute la partie, comme avant)
    put(2, 2, "hamlet:Ostrel", "F02")             # une veillée où il était
    assert w.repeated_line(text, me)["speaker"] == "F02"
    w.events.index["a1"] = {"type": "assembly_start", "season": 1, "payload": {"scope": "hamlet:Ostrel", "participants": [me.id]}}
    w.events.index.pop("u2")
    put(3, 1, "hamlet:Ostrel", "F02")             # il y était, mais deux saisons plus tôt : hors portée
    assert w.repeated_line(text, me) is None
    put(4, 2, "hamlet:Ostrel", me.id, ("quota", 2.0))      # lui-même, la saison passée, avec cette proposition
    assert w.repeated_line(text, me, ("quota", 2.0)) is None                # il maintient sa position
    assert w.repeated_line(text, me, ("quota", 3.0))["speaker"] == me.id    # une autre proposition : c'est une redite
    assert w.repeated_line(text, me, None)["speaker"] == me.id


def test_a_fisher_banned_at_home_but_reauthorised_on_a_shore_fishes_there_openly(tmp_path):
    w = village_world(tmp_path, "shore")
    f = of(w, "Ostrel")[0]
    w.banned[f.id] = 1
    w.shore_bans[(f.id, "Hennad")] = False
    dec = {"event_id": "d0", "payload": {"observed": {"stock_estimate": 100.0, "stock_true": 100.0}}}
    now = w.clock.season_start(1) + w.T["fishing_open_day"]
    t = w.open_trip(f, 2.0, dec, 0.0)
    assert t.secret
    out = w.start_outing(t, {"delay_h": 0, "hours": 3.0, "target": 1.0, "place": "voisine"}, now)
    assert not t.secret and out["zone"] == "Hennad" and "rive" not in out["flags"]       # seule cette rive lui est permise
    w.banned[of(w, "Ostrel")[1].id] = 1
    t3 = w.open_trip(of(w, "Ostrel")[1], 2.0, dec, 0.0)
    out3 = w.start_outing(t3, {"delay_h": 0, "hours": 3.0, "target": 1.0, "place": "voisine"}, now)
    assert t3.secret                                                                      # aucune rive ouverte : en cachette


def test_an_established_fact_serves_only_who_knows_it(tmp_path):
    w = village_world(tmp_path, "leak")
    liar, far, _ = setup_lie(w)
    w.reports[(liar.id, 1)] = {"sim_time": 0.0, "event_id": "e", "payload": {"declared": 1.0}}
    mate = of(w, "Tilque")[0]
    assert w.known_catch(liar.id, 1, 99.0, mate) == 5.0 and w.known_catch(liar.id, 1, 99.0, far) == 1.0
    assert w.trust_facts(mate, 1, 99.0, None)[liar.id].get("lie") and not w.trust_facts(far, 1, 99.0, None).get(liar.id, {}).get("lie")
    assert "mensonge" not in w.sanction_brief(far, liar.id, 1) and "mensonge" in w.sanction_brief(mate, liar.id, 1)


def test_a_village_rule_is_the_villages_own(tmp_path):
    w = village_world(tmp_path, "scope")
    a = of(w, "Ostrel")[0]
    asm = Assembly("hamlet:Ostrel", [x.id for x in of(w, "Ostrel")], 1, 99.0)
    # hors portée, ramenée au village : un repos (le lac entier) ou une réserve du large deviennent la réserve de sa rive
    assert w.read_proposal({"proposition_type": "repos", "proposition_valeur": 1, "proposition_cible": "Vellmor"}, a) == ("reserve", 1.0, "Ostrel")
    assert w.read_proposal({"proposition_type": "reserve", "proposition_valeur": 2, "proposition_cible": "large"}, a) == ("reserve", 2.0, "Ostrel")
    assert w.proposal_scope({"proposition_cible": "Vellmor"}, "quota", asm) == "hamlet:Ostrel"
    # sa rive vaut pour tous ceux qui y pêchent ; ses pêcheurs la portent où qu'ils pêchent
    w.norms.append(Norm("hamlet:Ostrel", 2.0, 1, "P1", 0.0, "e", [], "reserve", "Ostrel", None))
    visitor, native = of(w, "Hennad")[0], a
    assert "Ostrel" not in w.rule_view(visitor, 1, 1.0, w.lake)["reserved"]
    assert "Ostrel" in w.rule_view(visitor, 1, 1.0, w.lake, shore="Ostrel")["reserved"]
    assert "Ostrel" in w.rule_view(native, 1, 1.0, w.lake)["reserved"] and "Ostrel" in w.rule_view(native, 1, 1.0, w.lake, shore="Tilque")["reserved"]
    # en mode vallée, rien ne change
    v, _, _ = make_world(tmp_path, "valleyrule", population__custom=POP)
    assert v.read_proposal({"proposition_type": "repos", "proposition_valeur": 1, "proposition_cible": "Vellmor"}, v.fishers[0])[0] == "repos"
