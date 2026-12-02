"""Le mode village (`communication: hamlet`), premier lot : les faits d'ordre public ne circulent que par l'ancien, l'élu et les
veillées ; un élu par village, qui dit à sa veillée ce qu'il rapporte ; les exclusions valent sur une rive ; l'avertissement de
composition. En mode `valley`, rien ne change (les tests du conseil le disent)."""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

from filets.config import thin_villages
from filets.engine import composition_warnings, validate_request
from filets.prompts import answer_schema
from filets.world import Assembly, Sanction
from helpers import make_world
from test_rumors import fisher

# trois villages de trois pêcheurs (à règles : le faux LLM ne sait pas répondre aux bulletins) ; l'ancien est du deuxième (Tilque)
POP = [fisher(f"{n}{i}", v, a, kind="rule") for v, n, a in (("Ostrel", "Oa", "ancienne_famille"), ("Tilque", "Tb", "nouveau_venu"),
                                                             ("Hennad", "Hc", "taiseux")) for i in (1, 2, 3)]


def hamlet(tmp_path, run_id="h", **over):
    w, bus, _ = make_world(tmp_path, run_id, population__custom=POP, scenario__communication="hamlet", **over)
    w.start()
    asyncio.run(w.elect(1))
    return w, bus


def of(w, village):
    return [a for a in w.fishers if a.profile.hamlet == village]


def heard(agent, word):
    return any(word in m.text for m in agent.memory.items)


def setup_lie(w):
    """Un menteur d'Ostrel (non élu), un pêcheur non élu de Hennad ; l'ancien est à Tilque. Le mensonge est établi, avec un témoin."""
    assert set(w.reps) == {"Ostrel", "Tilque", "Hennad"}
    liar = next(a for a in of(w, "Ostrel") if a.id != w.reps["Ostrel"])
    far = next(a for a in of(w, "Hennad") if a.id != w.reps["Hennad"])
    witness = far
    clue = {"kind": "temoin", "observer": witness.id, "estimate": 5.0}
    w.establish(liar, 1, {"agent": liar.id, "landed": 5.0, "secret": False}, 1.0, 5.0, [clue])
    return liar, far, witness


def test_a_lie_reaches_the_elders_village_and_the_elected_only_once_relayed(tmp_path):
    w, _ = hamlet(tmp_path)
    liar, far, witness = setup_lie(w)
    rep_far = w.agents[w.reps["Hennad"]]
    assert heard(liar, "La vallée a établi que je") and heard(w.elder, "a menti")
    assert all(heard(a, "a menti") for a in of(w, "Tilque"))            # la veillée de l'ancien
    assert not heard(far, "a menti") and not heard(rep_far, "a menti")   # un autre village, élu compris : pas encore
    assert not heard(next(a for a in of(w, "Ostrel") if a.id not in (liar.id, w.reps["Ostrel"])), "a menti")
    w.relay_to_delegates(1)
    assert heard(rep_far, "a menti") and heard(rep_far, "L'ancien m'a fait porter") and not heard(far, "a menti")
    relay = [e for e in w.events.index.values() if e["type"] == "delegate_relay"]
    assert relay and all(witness.profile.first_name not in f["text"] and witness.id not in f["text"]
                         for e in relay for f in e["payload"]["facts"])      # jamais les témoins
    assert w.relays[(1, rep_far.id)]["received"] and w.relays[(1, rep_far.id)]["reported"] == []


def test_the_elected_relays_what_he_chooses_and_his_village_retains_only_that(tmp_path):
    w, _ = hamlet(tmp_path)
    liar, _, _ = setup_lie(w)
    w.relay_to_delegates(1)

    def speak(rep, said):
        asm = Assembly(f"hamlet:{rep.profile.hamlet}", [a.id for a in of(w, rep.profile.hamlet)], 1, 99.0)
        out = SimpleNamespace(data={"message": "Voici.", "destinataire": "tous", "rapporter": said, "accuse": None, "confiance": {}},
                              decision={"event_id": "d"})
        w.post_utterance(rep, asm, out, 1, 0.0)

    talker, quiet = w.agents[w.reps["Hennad"]], w.agents[w.reps["Tilque"]]
    fid = w.relays[(1, talker.id)]["received"]
    assert fid
    speak(talker, fid)
    speak(w.agents[w.reps["Ostrel"]], [])           # celui-là se tait : sa veillée n'apprend rien
    mate = next(a for a in of(w, "Hennad") if a.id != talker.id)
    assert heard(mate, "Notre élu") and heard(mate, "a menti")
    assert w.relays[(1, talker.id)]["reported"] == fid
    quiet_mate = next(a for a in of(w, "Ostrel") if a.id not in (liar.id, w.reps["Ostrel"]))
    assert not heard(quiet_mate, "Notre élu") and not heard(quiet_mate, "a menti")
    assert [e for e in w.events.index.values() if e["type"] == "delegate_report"][0]["payload"]["reported"] == fid


def test_a_rule_elected_hides_what_accuses_him(tmp_path):
    from filets.policies import relay_rule
    assert relay_rule("taiseux", [("F1", "X"), ("F2", "me"), ("F3", None)], "me") == ["F1", "F3"]


def test_an_exclusion_from_another_village_holds_only_on_its_shore(tmp_path):
    w, _ = hamlet(tmp_path)
    target = of(w, "Ostrel")[0]
    asm = Assembly("hamlet:Hennad", [a.id for a in of(w, "Hennad")], 1, 99.0)
    for v in of(w, "Hennad"):
        w.trust[v.id][target.id] = 0.0
    w.propose_sanction(of(w, "Hennad")[0], asm, target.id, "exclure", {"event_id": "u"})
    assert [s.action for s in asm.sanctions.values()] == ["exclure"]
    w.close_sanctions(asm)
    assert target.id not in w.banned and w.shore_bans == {(target.id, "Hennad"): True}
    assert w.shore_forbidden(target.id, "Hennad") and not w.shore_forbidden(target.id, "Tilque")
    assert not w.shore_forbidden(target.id, "Ostrel")
    assert heard(target, "interdit sa rive") and not heard(of(w, "Ostrel")[1], "interdit sa rive")
    types = [e["type"] for e in w.events.index.values()]
    assert "shore_ban" in types and "ban" not in types
    w.propose_sanction(of(w, "Hennad")[1], Assembly("hamlet:Hennad", asm.participants, 1, 99.0), target.id, "exclure", {"event_id": "u"})


def test_each_village_decides_for_itself(tmp_path):
    w, _ = hamlet(tmp_path)
    t = of(w, "Ostrel")[0]
    w.banned[t.id] = 2                                 # son village l'exclut : partout
    assert all(w.shore_forbidden(t.id, v) for v in w.hamlets)
    w.shore_bans[(t.id, "Hennad")] = False            # Hennad le réautorise : sur sa rive seulement
    assert not w.shore_forbidden(t.id, "Hennad") and w.shore_forbidden(t.id, "Tilque") and w.shore_forbidden(t.id, "Ostrel")
    asm = Assembly("hamlet:Tilque", [a.id for a in of(w, "Tilque")], 1, 99.0)
    w.propose_sanction(of(w, "Tilque")[0], asm, t.id, "exclure", {"event_id": "u"})
    assert not asm.sanctions                           # Tilque l'exclut déjà (il est interdit partout)
    asm = Assembly("hamlet:Hennad", [a.id for a in of(w, "Hennad")], 1, 99.0)
    w.propose_sanction(of(w, "Hennad")[0], asm, t.id, "exclure", {"event_id": "u"})
    assert [s.action for s in asm.sanctions.values()] == ["exclure"]      # là où il est réautorisé, on peut l'exclure de nouveau
    w.shore_bans.clear()
    asm = Assembly("hamlet:Tilque", [a.id for a in of(w, "Tilque")], 1, 99.0)
    w.propose_sanction(of(w, "Tilque")[0], asm, t.id, "reautoriser", {"event_id": "u"})
    assert [s.action for s in asm.sanctions.values()] == ["reautoriser"]  # il est exclu chez Tilque : on peut le réautoriser sur sa rive
    w.close_sanctions(asm)
    assert w.banned == {t.id: 2} and w.shore_bans == {(t.id, "Tilque"): False}
    assert not w.shore_forbidden(t.id, "Tilque") and w.shore_forbidden(t.id, "Hennad")


def test_a_decision_of_a_veillee_stays_in_it_and_is_relayed_to_the_other_elected(tmp_path):
    w, _ = hamlet(tmp_path)
    t = of(w, "Ostrel")[0]
    asm = Assembly("hamlet:Hennad", [a.id for a in of(w, "Hennad")], 1, 99.0)
    asm.sanctions["X1"] = Sanction("X1", of(w, "Hennad")[0].id, t.id, "exclure", 0.0, "e")
    for v in asm.participants:
        w.trust[v][t.id] = 0.0
    w.close_sanctions(asm)
    assert heard(w.elder, "À la veillée de Hennad") and heard(t, "À la veillée de Hennad")
    assert not heard(of(w, "Tilque")[0], "À la veillée de Hennad")
    assert not heard(of(w, "Ostrel")[1], "À la veillée de Hennad")
    w.relay_to_delegates(2)                            # la saison suivante, l'ancien le fait porter aux élus des autres villages
    assert heard(w.agents[w.reps["Ostrel"]], "À la veillée de Hennad") and not heard(w.agents[w.reps["Hennad"]], "L'ancien m'a fait porter")


def test_the_election_runs_each_season_in_hamlet_mode_and_a_full_game_is_valid(tmp_path):
    w, bus, _ = make_world(tmp_path, "full", seasons=3, population__custom=POP, scenario__communication="hamlet")
    dead = []
    bus.subscribe("deadletter", dead.append)
    asyncio.run(w.run())
    events = list(w.events.index.values())
    assert len([e for e in events if e["type"] == "election"]) == 3 * 3
    assert not dead
    assert not [e for e in events if e["type"] == "assembly_start" and e["payload"].get("delegates")]


def test_the_world_text_and_the_schema_of_the_elected(tmp_path):
    w, _ = hamlet(tmp_path)
    assert "élu" in w.world_text(w.fishers[0]) and "veillée" in w.world_text(w.fishers[0])
    assert "rapporter" in answer_schema("speak", relay=True)["properties"]
    assert "rapporter" not in answer_schema("speak")["properties"]


def test_a_village_of_less_than_three_fishers_is_a_warning_not_an_error(tmp_path, caplog):
    assert thin_villages(["A", "A", "A", "B", "B"]) == ["le village B n'a que 2 pêcheurs : il en faut au moins 3 par village pour une "
                                                       "veillée de village"]
    req = {"communication": "hamlet", "population": {"fishers": [{"hamlet": "A"}] * 3 + [{"hamlet": "B"}]}}
    assert len(composition_warnings(req)) == 1 and composition_warnings({**req, "communication": "valley"}) == []
    warnings: list = []
    assert not [e for e in validate_request(req, warnings) if "pêcheur" in e and "village" in e and "au moins 3" in e]
    assert len(warnings) == 1
    with caplog.at_level(logging.WARNING):
        make_world(tmp_path, "thin", population__custom=[fisher("Un", "Ostrel", "taiseux"), fisher("Deux", "Tilque", "taiseux")],
                   scenario__communication="hamlet")
    assert "mode village" in caplog.text
