"""P2 : un seul calcul de ce qu'une sortie peut rapporter dans un lac ; P11 : une réserve pêchable commune par lac et par saison."""
import pytest

from filets import prompts
from helpers import make_world

TWO = [{"name": "Vellmor", "capacity": 100, "stock_ratio": 1.0, "villages": ["Ostrel", "Bramois"]},
       {"name": "Orsane", "capacity": 100, "stock_ratio": 1.0, "villages": ["Tilque", "Hennad"]}]


def _decision(stock=100.0):
    return {"event_id": "d0", "payload": {"observed": {"stock_estimate": stock, "stock_true": stock}}}


def test_a_share_used_up_at_home_leaves_the_whole_hold_in_another_lake(tmp_path):
    world, _, _ = make_world(tmp_path, "reach", population__fishers=8, lake__lakes=TWO, economy__luck=0.0)
    home, away = world.lakes["Vellmor"], world.lakes["Orsane"]
    a = next(f for f in world.fishers if world.lake_of(f) is home)
    trip = world.open_trip(a, 3.0, _decision(), 0.0)
    trip.taken[home.name] = world.hold_of(a, 20.0, home)               # son lac est presque vide : toute sa part de chez lui est prise
    assert world.outing_reach(a, trip, home, 20.0) == 0.0
    there = world.outing_reach(a, trip, away, 100.0)
    assert there == pytest.approx(min(world.cale_of(a, 7.0), world.boat_cap[a.id] - trip.taken[home.name]), abs=1e-3) and there > 0
    opt = next(o for o in world.lake_options(a, 90.0, 0.0, trip) if o["name"] == "Orsane")
    assert opt["hold"] > 0 and opt["hold"] <= there + 1e-9               # (le lointain est estimé : même formule, autre stock)
    text = prompts.lake_options_block({"lake_options": [opt], "boat_capacity": 0.0, "price": 100.0, "capacity": 100.0,
                                       "stock_estimate": 90.0, "lake_name": "Lac de Vellmor"})
    assert prompts.cap_text(opt["hold"]) in text                         # l'invite annonce le chiffre que le moteur applique
    # en sortie, tout est à l'échelle d'une sortie : la route d'une sortie, sans les sorties perdues de la saison
    one = prompts.lake_options_block({"lake_options": [opt], "boat_capacity": 0.0, "price": 100.0, "capacity": 100.0, "outing": True,
                                      "stock_estimate": 90.0, "lake_name": "Lac de Vellmor"})
    assert f"jusqu'à {prompts.cap_text(opt['hold'])} t sur cette sortie" in one and "sur la saison" not in one
    assert f"cette sortie y coûterait {opt['cost_outing']:.0f} écus de route" in one


def test_locals_and_visitors_share_one_reserve_per_lake_and_season(tmp_path):
    world, _, _ = make_world(tmp_path, "reserve", population__fishers=8, lake__lakes=TWO, economy__luck=0.0)
    home = world.lakes["Vellmor"]
    for a in world.fishers:                                              # les locaux de Vellmor et les visiteurs d'Orsane, tous à Vellmor
        world.apply_catch(a, 100.0, _decision(), 0.0, lake_name="Vellmor")
    taken = 100.0 - home.stock
    assert 0 < taken <= world.hold_fraction * 100.0 + 1e-6
