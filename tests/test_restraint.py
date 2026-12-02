"""P12 : la part pêchable à 0,8, les indicateurs de retenue, l'interrupteur du repère des anciens."""
from filets.indicators import IndicatorEngine
from filets.prompts import surplus_line
from helpers import make_world
from test_hold_reach import TWO, _decision


def test_the_default_hold_fraction_is_eight_tenths_and_the_reserve_follows_it(tmp_path):
    world, _, _ = make_world(tmp_path, "huit", population__fishers=8, lake__lakes=TWO, economy__luck=0.0)
    assert world.hold_fraction == 0.8 and world.cfg["economy"]["hold_fraction"] == 0.8
    home = world.lakes["Vellmor"]
    for a in world.fishers:
        world.apply_catch(a, 100.0, _decision(), 0.0, lake_name="Vellmor")
    assert 0 < 100.0 - home.stock <= 0.8 * 100.0 + 1e-6


def _ev(n, t, payload, season=1):
    return {"type": t, "payload": payload, "run_id": "r", "event_id": f"e{n}", "sim_time": float(n), "sim_label": "", "season": season,
            "processed_at": 0.0}


def _plan(n, kind, value, cap):
    return _ev(n, "decision", {"agent": "f1", "agent_kind": kind, "decision_type": "plan", "info_horizon": 0.0, "used_event_ids": [],
                               "value": value, "cap": cap})


def test_restraint_indicators_come_from_the_plans_and_the_catch():
    eng = IndicatorEngine()
    agents = [{"id": "f1", "role": "pecheur", "hamlet": "A"}, {"id": "f2", "role": "pecheur", "hamlet": "A"}]
    out = [eng.ingest(e) for e in [
        _ev(0, "run_start", {"lake": {"capacity": 100.0, "sustainable_yield": 10.0, "stock": 100.0}, "agents": agents}),
        _ev(1, "season_start", {}),
        _plan(2, "llm", 4.0, 4.0), _plan(3, "llm", 3.0, 4.0), _plan(4, "llm", 3.9, 4.0), _plan(5, "rule", 4.0, 4.0),   # (3,8 = 95 % : atteint)
        _ev(6, "catch", {"agent": "f1", "landed": 5.0, "stock_at_action": 90.0, "stock_at_horizon": 90.0}),
        _ev(7, "season_end", {"wealth": {}, "stock": 90.0}),
    ]]
    v = out[-1]["values"]
    assert v["plans_llm"] == 3 and abs(v["plans_at_cap"] - 2 / 3) < 1e-3 and v["harvest_msy"] == 0.5


def test_the_elders_mark_can_drop_its_per_fisher_figures():
    obs = {"capacity": 100.0, "stock_estimate": 70.0, "n_fishers": 8, "growth": 0.3}
    assert surplus_line(obs).count("par pêcheur") == 2
    line = surplus_line({**obs, "elders_per_fisher": False})
    assert "par pêcheur" not in line and "vous êtes" not in line
    assert "20 tonnes au-dessus de la moitié" in line and "environ 8 t par saison" in line and "le lac ne le rend pas vite" in line
