"""P7 : la réponse complète d'un appel raté est gardée dans `s2_failures.jsonl` ; P13 : le plan ou la règle de sorties atteint
renvoie la décision au système 2."""
import asyncio
import json
from types import SimpleNamespace as NS

from filets import agents
from filets.llm import LLMResult
from filets.routing import S1, S2, choose_outing_system, season_reasons


def _world(tmp_path, answer):
    async def complete(agent_id, tier, purpose, messages, hint):
        return LLMResult(text=answer, status="ok", call_id="c1", model="m", completion_tokens=7)

    incidents = []
    world = NS(cfg={"llm": {}, "run": {"seed": 1}}, season=1, fishers=[], first_name=lambda i: i, recorder=NS(run_dir=tmp_path),
               router=NS(tiers={}, complete=complete), incident=lambda *a: incidents.append(a))
    return world, incidents


AGENT = NS(id="a1", archetype="x", is_fisher=True, profile=NS(tier="grand"))
LONG = '{"prise": 1.2, "justification": "' + "x" * 400          # JSON tronqué


def test_unparseable_answer_is_kept_whole(tmp_path):
    world, incidents = _world(tmp_path, LONG)
    data, res, _ = asyncio.run(agents._ask_llm(world, AGENT, "catch", [{"role": "user", "content": "q"}], {}))
    assert data is None and incidents[0][1] == "unparseable"
    row = json.loads((tmp_path / "s2_failures.jsonl").read_text(encoding="utf-8"))
    assert row["kind"] == "unparseable" and row["answer"] == LONG and row["messages"][0]["content"] == "q"
    assert row["call_id"] == "c1" and row["agent"] == "a1" and row["purpose"] == "catch" and row["completion_tokens"] == 7


def test_out_of_range_value_is_kept_with_its_bounds(tmp_path):
    world, incidents = _world(tmp_path, '{"prise": 99}')
    _, res, _ = asyncio.run(agents._ask_llm(world, AGENT, "catch", [], {}))
    assert agents._bound(world, AGENT, 99.0, 0.0, 3.0, res) == 3.0
    row = json.loads((tmp_path / "s2_failures.jsonl").read_text(encoding="utf-8"))
    assert row["kind"] == "out_of_range" and (row["value"], row["lo"], row["hi"], row["label"]) == (99.0, 0.0, 3.0, "prise")
    assert row["answer"] == '{"prise": 99}'


def test_no_recorder_writes_nothing(tmp_path):
    world, _ = _world(tmp_path, LONG)
    world.recorder = None
    asyncio.run(agents._ask_llm(world, AGENT, "catch", [], {}))
    assert not list(tmp_path.iterdir())


def _obs(**kw):
    return {"stock_estimate": 50.0, "outing": True, "taken": 1.0, "cale": 1.0, "days_left": 20, "done": 2,
            "plan": {"total": 5.0, "outings": 4}, **kw}


def test_plan_and_rule_outings_reached_send_the_decision_to_system_2():
    assert "sorties prévues au plan faites" not in season_reasons(_obs())
    assert "sorties prévues au plan faites" in season_reasons(_obs(done=4))
    assert "limite de sorties de la règle atteinte" not in season_reasons(_obs(outings_cap=3))
    assert "limite de sorties de la règle atteinte" in season_reasons(_obs(outings_cap=2))
    # seule une raison nouvelle compte : la même raison déjà vue à la décision précédente laisse le réflexe
    from filets.routing import snapshot
    prev = snapshot(_obs(done=4))
    assert choose_outing_system(_obs(done=4), prev)[0] == S1
    assert choose_outing_system(_obs(done=4), None)[0] == S2


# ============================================================ P3 : une seconde demande pour une valeur absurde
def _two_answers(tmp_path, *answers):
    seen, it = [], iter(answers)

    async def complete(agent_id, tier, purpose, messages, hint):
        seen.append(messages)
        return LLMResult(text=next(it), status="ok", call_id=f"c{len(seen)}", model="m", completion_tokens=3)

    world, incidents = _world(tmp_path, "")
    world.router.complete = complete
    return world, incidents, seen


def _plan_ask(world, first):
    msgs = [{"role": "user", "content": "plan ?"}]
    data = json.loads(first)
    _, res, _ = asyncio.run(agents._ask_llm(world, AGENT, "plan", msgs, {}))
    return asyncio.run(agents._ask_again_if_absurd(world, AGENT, "plan", msgs, {}, data, res, {}, "prise_saison", lambda d: 4.75,
                                                   "règle de repli", plan=True))


def test_an_absurd_plan_gets_one_second_request_with_the_limit_as_a_fact(tmp_path):
    world, incidents, seen = _two_answers(tmp_path, '{"prise_saison": 49}', '{"prise_saison": 3}')
    data, res, _ = _plan_ask(world, '{"prise_saison": 49}')
    assert data["prise_saison"] == 3 and len(seen) == 2 and seen[1][0]["content"].startswith("plan ?")
    assert "49 t" in seen[1][0]["content"] and "4.75 t cette saison" in seen[1][0]["content"]
    assert [(i[1], i[3]) for i in incidents] == [("invalid_value", "nouvelle réponse demandée")]
    assert json.loads((tmp_path / "s2_failures.jsonl").read_text(encoding="utf-8"))["kind"] == "out_of_range"


def test_a_second_absurd_answer_is_bounded_and_a_slight_excess_is_not_asked_again(tmp_path):
    world, incidents, seen = _two_answers(tmp_path, '{"prise_saison": 49}', '{"prise_saison": 49}')
    data, res, _ = _plan_ask(world, '{"prise_saison": 49}')
    assert len(seen) == 2 and agents._bound(world, AGENT, data["prise_saison"], 0.0, 4.75, res, "prise_saison") == 4.75
    assert [i[3] for i in incidents] == ["nouvelle réponse demandée", "bornage"]
    world, incidents, seen = _two_answers(tmp_path, '{"prise_saison": 6}')
    data, _, _ = _plan_ask(world, '{"prise_saison": 6}')             # 6 <= 1,5 x 4,75 : pas de seconde demande
    assert data["prise_saison"] == 6 and len(seen) == 1 and not incidents
    world, incidents, seen = _two_answers(tmp_path, '{"prise_saison": 49}', "pas du json")
    data, _, _ = _plan_ask(world, '{"prise_saison": 49}')            # seconde réponse illisible : data None, le repli habituel
    assert data is None and incidents[-1][1] == "unparseable"
