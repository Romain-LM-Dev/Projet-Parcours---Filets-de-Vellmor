"""Le monde de FILETS, mené par un seul ordonnanceur à événements (C3, C4 ; voir docs/temps.md).

Calendrier d'une saison (jours simulés depuis le début de la saison, configurable) :

    J0 06:00   ouverture de la pêche : chaque pêcheur décide de sa prise visée (la prise réelle dépend de la réussite du jour,
               de la saison de l'année et des événements : voir `climate.py`)
    J20        fermeture : aucune sortie ne commence plus ; une sortie commencée rentre normalement
    J25 18:00  veillée chez l'ancien (selon le mode de communication) : au conseil de la vallée, un élu par village et l'ancien ;
               propositions de quota, soutiens, promesses, accusations, exclusions, patrouille du lac
    J29        fin de la veillée : adoption d'une règle si au moins la moitié des élus présents la soutient
    J29 21:36  repeuplement du lac, bilan de saison, promesses tenues ou trahies

Un seul mode de temps (voir docs/temps.md) : réfléchir ne prend pas de temps simulé, agir en prend. Le joueur peut
mettre en pause, changer la vitesse ou arrêter (voir `control.GameControl`).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import difflib
import hashlib
import itertools
import json
import logging
import math
import random
import re
import unicodedata
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import prompts, rules
from .agents import Agent, _ask_llm, ballot, ballot_election, contact_say, debrief_villager, patrol_decision
from .climate import CYCLE, EVENTS, Climate
from .policies import patrol_vote, sanction_vote
from .clock import SimClock, day_words
from .config import ROOT, sustainable_yield
from .control import GameControl, StopRun
from .events import EventFactory, Recorder
from .lake import Lake
from .lakes import grid_of, lake_distance, lake_parcels, resolve_lakes, village_positions, world_size
from .memory import MemoryBank, MemoryStore, VectorMemory
from .objects import archive_run, make_objects
from .profiles import Profile, build_population, villages_of
from .rag import Retriever, VectorRetriever, lore_passage
from .scheduler import SeasonScheduler
from .schemas import validate_command
from .llm import LLMRouter, extract_json, to_number
from .vectors import PgVectorStore, make_embedder, postgres_dsn

log = logging.getLogger("filets.world")

# La confiance de chaque agent (pêcheurs et ancien) envers chaque pêcheur, de 0 (aucune) à 1 (totale), 0,5 au départ. Le
# moteur ne la fixe pas : chaque agent juge lui-même, à la veillée, ce que ce qu'il apprend de chacun change pour lui, selon sa
# morale et ses intérêts (une IA dans sa réplique, champ `confiance` ; un agent à règles selon son caractère,
# `policies.trust_rule`), de −3 à +3 pas de 0,1.
TRUST_START = 0.5
TRUST_STEP = 0.1
LOYAL = 0.8        # un témoin ne dénonce pas devant tous celui à qui il fait confiance à ce point

# Le lac a une zone par village (sa rive, où ses pêcheurs vont d'ordinaire) et le large : voir `World.zones`.
# Les indices et ce qu'ils pèsent dans le jugement de l'ancien (voir `World.weigh_evidence` et `scenario.detection`).
DETECTION = {"patrol": 0.9, "patrol_error": 0.12, "witness": 0.4, "witness_error": 0.3, "seen_leaving": 0.3, "lifestyle": 0.5,
             "lake_error": 0.03, "margin_t": 0.3, "margin_ratio": 0.25, "proof": 2.0}
PATROL = {"cost": 15, "legs": 3, "days": 14, "enabled": True, "count": 1}
PATROL_CAPTAINS = ["Aubry", "Berthe", "Corentin", "Dalia"]       # les capitaines des patrouilles, dans l'ordre (le premier : « PAT »)
EVIDENCE = {"patrouille": 3.0, "temoin": 1.0, "depart": 1.0, "train_de_vie": 0.5, "comptes": 0.5}
HOW = {"patrouille": "la patrouille du lac a mesuré sa barque", "temoins": "des voisins l'ont vu",
       "indices": "les indices concordaient"}
# Tolérance de mesure (arrondis) : en dessous, un écart entre prise et déclaration n'est pas une décision de cacher, donc pas un mensonge.
MIN_LIE_T = 0.05
PATROL_ACTIONS = ("patrouille", "fin_patrouille")      # les propositions du conseil qui ne visent aucun pêcheur
BREACH_WORD = {"quota": "quota dépassé", "reserve": "pêche dans la zone réservée", "repos": "pêche dans le lac au repos",
               "rive": "pêche sur une rive interdite",
               "sorties": "trop de sorties en mer", "bateau": "trop de poisson pour la taille de bateau permise"}
LOW_LAKE = 0.3                 # sous ce niveau du lac (part de la capacité), le poisson est plus dur à prendre
SKILL_STEP = 0.005             # rendement gagné par année d'expérience au-delà de 15 ans (perdu en deçà), de 0 à 40 ans


def day_word(factor: float) -> str:
    """Ce que rapporte la pêche par rapport à la prise visée, dit comme un pêcheur : « une bonne pêche »."""
    return ("très mauvaise" if factor < 0.6 else "mauvaise" if factor < 0.85 else "ordinaire" if factor < 1.15
            else "bonne" if factor < 1.4 else "excellente")


WEATHER_WORD = {"calme": "par temps calme", "ordinaire": "par temps ordinaire", "agité": "par temps agité",
                "tempête": "dans la tempête"}


def outings_text(outs: list[dict]) -> str:
    """Les sorties d'une saison, dites par le pêcheur : le temps qu'il a fait à chacune."""
    seen = {w: sum(o["weather"] == w for o in outs) for w in WEATHER_WORD}
    return f"Sur {len(outs)} sortie{'s' if len(outs) > 1 else ''} : " + ", ".join(
        f"{k} {WEATHER_WORD[w]}" for w, k in seen.items() if k) + "."


@dataclass
class Proposal:
    id: str
    author: str
    quota: float                     # la valeur de la règle (tonnes pour un quota, durée, nombre de sorties… : voir `rules`)
    t: float
    event_id: str
    scope: str
    kind: str = "quota"              # quota | reserve | repos | sorties | bateau
    target: str | None = None        # reserve : la zone ; repos : le lac

    @property
    def key(self) -> tuple:
        """Deux propositions ne se rejoignent que du même type, de la même cible et (pour un lac) de la même portée."""
        return (self.kind, self.target) + ((self.scope,) if self.scope.startswith("lake:") else ())


@dataclass
class Sanction:
    """Une proposition soumise au vote du conseil : interdire un pêcheur de pêche (`exclure`), lever son interdiction
    (`reautoriser`), ou installer (`patrouille`) / retirer (`fin_patrouille`) la patrouille du lac, qui ne vise personne."""
    id: str
    author: str
    target: str
    action: str
    t: float
    event_id: str
    votes: dict[str, bool] = field(default_factory=dict)       # votant -> pour (True) ou contre (False)


@dataclass
class Assembly:
    scope: str                       # "valley" ou "hamlet:<nom>" (une règle adoptée peut viser un lac : "lake:<nom>")
    participants: list[str]
    season: int
    close_t: float
    utterances: list[dict] = field(default_factory=list)       # événements `utterance`
    proposals: dict[str, Proposal] = field(default_factory=dict)
    support: dict[str, tuple[str, float, str]] = field(default_factory=dict)  # agent -> (proposal, t, event_id)
    stated: dict[str, tuple[str, str | None, float, str]] = field(default_factory=dict)     # agent -> (type, cible, valeur) qu'il a dit vouloir (proposé, ou promesse de quota)
    accused: list[tuple[float, str]] = field(default_factory=list)     # (instant, accusé) : qui a été mis en cause, et quand
    sanctions: dict[str, Sanction] = field(default_factory=dict)        # propositions soumises au vote (voir `Sanction`)
    delegates: bool = False          # le conseil des élus (un par village), et non tous les pêcheurs
    closed: bool = False

    @property
    def label(self) -> str:
        if self.scope == "valley":
            return "conseil de la vallée" if self.delegates else "toute la vallée"
        return f"village de {self.scope.split(':', 1)[1]}"


@dataclass
class Trip:
    """La pêche d'un pêcheur pour la saison (voir `World.open_trip`) : son plan, et chaque sortie qu'il décide l'une après l'autre
    (`outs`, avec ce que chacune a rapporté dans `got`). Le bilan `catch` vient à son dernier retour (`World.finish_trip`)."""
    agent: Agent
    requested: float                 # sa prise de saison visée (le plan)
    decision: dict                   # la décision d'ouverture (le plan)
    horizon: float
    declared: float | None           # ce qu'il comptait déclarer de la saison (None : la vérité)
    home: Lake
    secret: bool                     # interdit de pêche : il sort en cachette
    obs: dict                        # ce qu'il observait du lac à l'ouverture
    view: dict                       # les règles qui le visent (à sa dernière sortie)
    ration: float = 1.0
    stock_at_action: float | None = None
    outs: list[dict] = field(default_factory=list)       # ses sorties : jour, heures, temps, chance, rendement, lac, zone, coin…
    got: list[float] = field(default_factory=list)       # ce que chaque sortie faite a rapporté
    taken: dict[str, float] = field(default_factory=dict)    # ce qu'il a pris dans chaque lac cette saison
    before: float | None = None      # le stock du lac juste avant sa première sortie
    after: float | None = None       # … et juste après la dernière
    breach: set = field(default_factory=set)
    reopened: bool = False           # interdit chez lui, il pêche sur la rive où un autre village l'a réautorisé : à visage découvert
    done: bool = False


@dataclass
class Norm:
    scope: str                       # "valley", "hamlet:<village>" ou "lake:<lac>"
    quota: float
    effective_season: int
    proposal_id: str
    adopted_t: float
    event_id: str
    supporters: list[str]
    kind: str = "quota"
    target: str | None = None
    until: int | None = None         # dernière saison d'effet (règles à durée : reserve, repos)

    @property
    def value(self) -> float:
        return self.quota


class World:
    def __init__(self, cfg: dict, bus, run_id: str, record: bool = True, engine_id: str = "run", lobby: bool = False,
                 advised_speed: float | None = None):
        self.cfg = cfg
        self.bus = bus
        self.run_id = run_id
        self.engine_id = engine_id      # identifie le processus moteur dans les messages d'état
        self.lobby = lobby              # vrai si un salon (`serve`) peut lancer la partie suivante
        self.advised_speed = advised_speed   # vitesse d'affichage conseillée avec ce moteur d'IA (voir `catalog.LLM_OPTIONS`)
        self.ended = False
        seed = int(cfg["run"]["seed"])
        t = cfg["time"]
        self.T = t
        self.clock = SimClock(t["season_days"], t["sim_hours_per_second"], t["idle_speedup"], t["fast"])
        self.ctl = GameControl(self.clock)
        self.ctl.on_change = self.publish_status
        self.run_dir = ROOT / cfg["output"]["runs_dir"] / run_id
        self.recorder = Recorder(self.run_dir) if record else None
        if record:
            (self.run_dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2, default=str))
        self.events = EventFactory(run_id, self.clock, bus, self.recorder)
        self.events.when = self.when
        L = cfg["lake"]
        self.capacity = L["capacity_resolved"]           # (précisé plus bas, une fois les lacs créés : la somme de leurs capacités)
        self.econ = cfg["economy"]
        self.scn = dict(cfg["scenario"])
        self.comm = self.scn["communication"]
        self.visible = bool(self.scn["catches_visible"])
        mcfg = cfg["memory"]
        # Où vivent le corpus et les souvenirs : en mémoire (BM25, par défaut) ou dans PostgreSQL + pgvector ;
        # et où l'on archive la partie (stockage objet). Les connexions s'ouvrent au début de `run`.
        self.objects = make_objects(cfg)
        self.vectors = self.memory_bank = None
        if cfg["rag"].get("backend", "bm25") == "pgvector":
            embedder = make_embedder(cfg["rag"])
            self.vectors = PgVectorStore(postgres_dsn(cfg), embedder)
            self.memory_bank = MemoryBank(self.vectors, embedder, run_id)

        def memory_of(owner: str) -> MemoryStore:
            if self.memory_bank is not None:
                return VectorMemory(owner, mcfg["recency_decay_per_day"], mcfg["weights"], self.memory_bank)
            return MemoryStore(owner, mcfg["recency_decay_per_day"], mcfg["weights"])

        self.agents: dict[str, Agent] = {}
        lo, hi = t["departure_spread_days"]
        for i, p in enumerate(build_population(cfg)):
            arng = random.Random(seed * 1000 + i)
            self.agents[p.id] = Agent(p, memory_of(p.id), arng, p.wealth, offset_days=round(arng.uniform(lo, hi), 3),
                                      temper=round(0.85 + 0.3 * arng.random(), 3))
        self.fishers = [a for a in self.agents.values() if a.is_fisher]
        self.elder = next((a for a in self.agents.values() if not a.is_fisher), None)
        # la vallée : ses villages (une zone du lac chacun, plus le large), et son conseil, un élu par village
        self.hamlets = villages_of([a.profile for a in self.fishers])
        # les lacs : chacun son poisson, son repeuplement et ses villages (par défaut un seul, celui de Vellmor)
        self.lakes: dict[str, Lake] = {}
        self.lake_of_hamlet: dict[str, str] = {}
        resolved = resolve_lakes(L, self.hamlets, Counter(a.profile.hamlet for a in self.fishers))
        # la taille de la vallée (plus de villages et de lacs, plus de terre), et la maille de chaque lac, tirée de la graine
        self.world_size = world_size(len(self.hamlets), len(resolved))
        self.grid = grid_of(self.world_size)
        shapes = lake_parcels(len(resolved), int(self.cfg["run"]["seed"]), self.world_size)
        for d, parcels in zip(resolved, shapes):
            self.lakes[d["name"]] = Lake(d["capacity"], d["initial_ratio"], d["growth_rate"], L["collapse_ratio"],
                                         L["observation_noise"], d["name"], d["label"], parcels)
            for village in d["villages"]:
                self.lake_of_hamlet[village] = d["name"]
        # où sont les villages dans le sol, et la rive de chacun : les parcelles de son lac plus proches de lui que des autres villages
        names = list(self.lakes)
        self.village_xy = village_positions(self.hamlets, {h: names.index(n) for h, n in self.lake_of_hamlet.items()}, len(names),
                                            self.world_size)
        self.sectors: dict[str, dict[str, list[int]]] = {}
        for name, lake in self.lakes.items():
            mine = [h for h, n in self.lake_of_hamlet.items() if n == name]
            sec: dict[str, list[int]] = {h: [] for h in mine}
            for k, p in enumerate(lake.parcels):
                sec[min(mine, key=lambda h: self._parcel_dist(p, h))].append(k)
            self.sectors[name] = sec
        self.lake = next(iter(self.lakes.values()))       # le premier : le seul, dans la vallée de base
        self.multi = len(self.lakes) > 1
        self.capacity = sum(lake.capacity for lake in self.lakes.values())
        self.lake_fishers = {name: sum(1 for a in self.fishers if self.lake_of_hamlet[a.profile.hamlet] == name)
                             for name in self.lakes}
        self.collapsed: set[str] = set()                  # les lacs déjà signalés effondrés
        self.season_stock = {name: lake.stock for name, lake in self.lakes.items()}     # le poisson de chaque lac à l'ouverture de la saison
        self.season_taken = dict.fromkeys(self.lakes, 0.0)          # ce que tous les bateaux (locaux ou visiteurs) y ont pris depuis (`land_outing`)
        self.zones = [*self.hamlets, *(self.large_zone(lake) for lake in self.lakes.values())]
        self.delegates = self.scn.get("council", "delegates") == "delegates"
        self.reps: dict[str, str] = {}           # village -> pêcheur élu pour le représenter au conseil
        self.last_council: Assembly | None = None    # le dernier conseil de la vallée : les absents en apprennent la suite
        # les bateaux : la prise d'un pêcheur ne dépasse ni la cale de son bateau, ni sa part du poisson qu'il y a dans son lac (au
        # plus `economy.hold_fraction` (0,8 par défaut) du stock actuel, partagée entre les bateaux du lac en proportion de leur cale :
        # voir `hold_of`) ; au moins la prise minimale visée
        self.boats = self.econ["boats"]
        self.boat_cap = {a.id: float(self.boats[a.profile.boat]["capacity"]) for a in self.fishers}
        self.lake_boats = {name: sum(self.boat_cap[a.id] for a in self.fishers if self.lake_of_hamlet[a.profile.hamlet] == name)
                           for name in self.lakes}
        self.hold_fraction = float(self.econ.get("hold_fraction", 0.8))
        self.travel_days = float(self.econ.get("travel_days", 1.5))      # jours de route pour traverser toute la carte
        self.travel_price = float(self.econ.get("travel_cost", 10.0))    # écus par jour de mer
        self.hold = {a.id: self.hold_of(a, self.lake_of(a).capacity) for a in self.fishers}     # au mieux : le lac plein
        self.boat_max = max(float(b["capacity"]) for b in self.boats.values())       # le plus gros bateau qui existe
        self.max_catch = max(self.hold.values(), default=0.0)
        self.min_catch = min(self.econ.get("min_catch", 0.0), min(self.hold.values(), default=0.0))
        values = {"capacity": f"{self.capacity:.0f}", "half_capacity": f"{self.capacity / 2:.0f}",
                  "n_fishers": len(self.fishers), "price": self.econ["price_per_tonne"],
                  "upkeep": self.econ["upkeep_per_season"]}
        places = (tuple(self.hamlets), self.elder.profile.hamlet if self.elder else "")     # (registres des villages sans registre écrit)
        if self.vectors is not None:
            self.retriever = VectorRetriever(ROOT / cfg["rag"]["corpus_dir"], values, self.vectors, self.vectors.embedder,
                                             self.objects, float(cfg["rag"].get("min_score", 0.0)), *places)
            self.retriever.run_id = self.run_id
        else:
            self.retriever = Retriever(ROOT / cfg["rag"]["corpus_dir"], values, *places)
        self.router = LLMRouter(cfg, self.clock, self.events, seed, self.ctl)
        self.norms: list[Norm] = []          # historique complet, dans l'ordre d'adoption
        self.promises: dict[tuple[str, int], tuple[float, str]] = {}
        self.promise_memories: dict[tuple[str, int], object] = {}   # promesse épinglée en cours
        # ce que chacun a déclaré à l'ancien (événements `report`, par (agent, saison)) : le seul chiffre que les autres
        # connaissent ; et les déclarations mensongères, par événement `report` ({agent, season, declared, landed, found_t})
        self.reports: dict[tuple[str, int], dict] = {}
        self.lies: dict[str, dict] = {}
        self.trust = {o: {s.id: TRUST_START for s in self.fishers if s.id != o} for o in self.agents}
        # la détection : sorties de chaque saison ({agent, zone, landed, secret, patrol, event_id}), indices (payload de `clue`
        # + saison, instant), comptes du lac, accusations ((instant, accusé, accusateur)), et ce que la vallée tient pour établi
        # ((agent, saison) -> {value, t, how, secret}) ; ses propres tirages, pour ne pas déplacer les autres hasards
        self.detection = {**DETECTION, **(self.scn.get("detection") or {})}
        self.trips: dict[int, list[dict]] = {}
        self.live: dict[str, Trip] = {}            # la pêche en cours de chaque pêcheur (de son plan à son dernier retour)
        self.clues: list[dict] = []
        self.audits: dict[int, dict] = {}
        self.accusations: dict[int, list[tuple[float, str, str]]] = {}
        self.established: dict[tuple[str, int], dict] = {}
        self.lie_rng = random.Random(seed + 7)
        self._investigated_season = self._weighed_season = 0
        self.banned: dict[str, int] = {}         # pêcheur interdit de pêche -> saison où l'interdiction a pris effet
        # mode village : un pêcheur d'un autre village, exclu (True) ou réautorisé (False) sur la seule rive de ce village
        self.shore_bans: dict[tuple[str, str], bool] = {}      # (pêcheur, village) -> exclu ou réautorisé
        # mode village : les faits d'ordre public que l'ancien fait porter aux élus (F1, F2…), ceux qui ne lui ont pas encore été portés,
        # ce que chacun en connaît, et ce que chaque élu a reçu et rapporté à sa veillée, par saison
        self._fid = itertools.count(1)
        self.facts: dict[str, dict] = {}
        self.pending_facts: list[str] = []
        self.knows: dict[str, set[str]] = {}
        self.est_fact: dict[tuple[str, int], str] = {}         # (pêcheur, saison) -> le fait « mensonge ou infraction établi »
        self.audit_fact: dict[int, str] = {}                   # saison -> le fait « bilan du lac »
        self.relays: dict[tuple[int, str], dict] = {}          # (saison, élu) -> {"received": [ids], "reported": [ids]}
        self.doubts: dict[str, list[dict]] = {}                # pêcheur -> les faits que son élu avait reçus et n'a pas rapportés, appris en route
        # la patrouille du lac, si le conseil en a voté une ({since, proposal_id}) ; ses étapes de la saison ({zone, from_day,
        # to_day}, en jours depuis le début de la saison) ; le climat de la saison (saison de l'année, événements)
        self.patrol: dict | None = None
        self.patrol_cfg = {**PATROL, **(self.scn.get("patrol") or {})}
        self.patrol_count = max(0, min(int(self.patrol_cfg.get("count", 1)), len(PATROL_CAPTAINS)))
        # la patrouille fait-elle partie de cette partie ? (menu) ; il y en a `count`, chacune avec son capitaine
        self.patrol_on = bool(self.patrol_cfg.get("enabled", True)) and self.patrol_count > 0
        if self.patrol_on and self.patrol_cfg.get("from_season"):   # patrouille installée d'emblée, sans vote (expériences de comparaison)
            self.patrol = {"since": int(self.patrol_cfg["from_season"]), "proposal_id": "config"}
        self.patrol_legs: dict[int, list[dict]] = {}
        self.patrol_log: dict[int, list[str]] = {}       # ce que la patrouille a relevé, saison par saison
        # son capitaine est un agent à part entière (il réfléchit comme l'ancien : une IA, ou des règles) ; il n'est ni pêcheur ni
        # de l'ancien : il ne siège pas, ne vote pas, ne juge pas
        self.patrol_agents: list[Agent] = []
        if self.patrol_on:
            kind = self.elder.profile.kind if self.elder else cfg["population"].get("elder_kind", "llm")
            for i in range(self.patrol_count):
                cid, first = ("PAT" if i == 0 else f"PAT{i + 1}"), PATROL_CAPTAINS[i]
                self.patrol_agents.append(Agent(Profile(
                    id=cid, name=f"Capitaine {first}, la patrouille", hamlet=self.elder.profile.hamlet if self.elder else self.hamlets[0],
                    archetype="patrouille", archetype_label="la patrouille du lac", experience=30, debt_payment=0, wealth=0,
                    traits="", voice="bref, précis, sans illusion", kind=kind, tier="grand" if kind == "llm" else None,
                    role="patrouille", first_name=first, boat=""), memory_of(cid), random.Random(seed * 1000 + 999 - i), 0.0))
        self.patrol_agent: Agent | None = self.patrol_agents[0] if self.patrol_agents else None      # la première
        self.climate = Climate(cfg, seed)
        self.conditions = self.climate.conditions()
        self.season = 0
        self.stop_requested = False
        self.stopped_reason = "completed"
        self._pid = itertools.count(1)
        self._xid = itertools.count(1)       # propositions d'exclure ou de réautoriser : X1, X2…
        self.collapse_flagged = False
        self.obs_rng = random.Random(seed + 99)
        self.assemblies: list[Assembly] = []
        self.rumors: list[dict] = []         # annonces diffusées par le joueur : {text, season, t, event_id}
        self.thinking: list[str] = []          # les agents dont une décision est en cours (l'ordonnanceur la tient à jour), dans l'état du moteur
        # fournisseurs d'IA réellement utilisés par la partie (pour que l'interface adapte ses conseils)
        self.ai_providers = sorted({cfg["llm"]["tiers"][a.profile.tier]["provider"] for a in self.agents.values()
                                    if a.profile.kind == "llm" and a.profile.tier})

    # ------------------------------------------------------------ utilitaires
    def heal_event_ids(self, renamed: dict[str, str]) -> None:
        """Les événements d'une décision parallèle reçoivent leur identifiant définitif quand ils sont émis (voir `EventFactory.flush`) :
        ce que les agents ont retenu de l'identifiant provisoire est corrigé ici."""
        for a in self.agents.values():
            for e in a.stock_seen:
                if e["event_id"] in renamed:
                    e["event_id"] = renamed[e["event_id"]]

    def incident(self, agent: str, itype: str, detail: str, handled_by: str, call_id: str | None = None):
        self.events.emit("incident", {"agent": agent, "incident_type": itype, "detail": detail[:300],
                                      "handled_by": handled_by, "llm_call_id": call_id}, actor=agent)

    def remember(self, agent: Agent, text: str, kind: str, importance: float, pinned=False,
                 expires_season=None, source_event_id=None, t: float | None = None):
        t = self.clock.now() if t is None else t
        m = agent.memory.add(t, text, kind, importance, pinned, expires_season, source_event_id)
        ev = self.events.emit("memory_write", {"agent": agent.id, "memory_id": m.id, "text": text, "kind": kind,
                                               "importance": importance, "pinned": pinned,
                                               "source_event_id": source_event_id}, actor=agent.id, sim_time=t)
        m.event_id = ev["event_id"]
        return m

    def add_lore(self, agent: str, text: str, source_event_id: str, scope: str, importance: float):
        """Un moment marquant qui caractérise `agent` entre dans le RAG de CETTE partie (ce que « la vallée sait » de lui) :
        `scope` = « all » (la vallée entière) ou un hameau. Rien d'écrit sur le disque, rien pour une autre partie."""
        assert scope == "all" or scope in self.hamlets, f"portée de lore inconnue : {scope!r} (un nom de hameau, sans « hamlet: »)"
        t = self.clock.now()
        p = lore_passage(source_event_id, agent, text, [scope], t, importance)
        self.retriever.add_lore(p, int(self.cfg["rag"].get("lore_per_agent", 4)))
        self.events.emit("lore_added", {"agent": agent, "text": text,
                                        "source_event_id": source_event_id, "scope": scope, "importance": importance},
                         actor=agent, sim_time=t)

    @property
    def village_mode(self) -> bool:
        """Mode village (`communication: hamlet`) : une veillée par village ; les faits d'ordre public ne circulent que par l'ancien,
        les élus et les veillées."""
        return self.comm == "hamlet"

    def circle(self, subject: str | None = None) -> list[Agent]:
        """Mode village : ceux qui apprennent un fait établi par l'ancien devant sa veillée : lui, ceux de son village, et la personne
        qu'il vise."""
        ids = {subject} if subject else set()
        if self.elder:
            ids |= {self.elder.id, *(a.id for a in self.fishers if a.profile.hamlet == self.elder.profile.hamlet)}
        return [a for a in self.agents.values() if a.id in ids]

    def lore_scope(self, fallback: str | None = None) -> str:
        """La portée du corpus d'un fait établi : toute la vallée, ou (mode village) le village de l'ancien, où il se dit."""
        if not self.village_mode:
            return "all"
        home = self.elder.profile.hamlet if self.elder else fallback
        return home if home in self.hamlets else "all"

    def public_fact(self, season: int, kind: str, text: str, subject: str | None = None, origin: str | None = None) -> dict:
        """Un fait d'ordre public (mensonge ou infraction établi, bilan du lac, règle ou exclusion d'une veillée) : il a un identifiant
        court et attend que l'ancien le fasse porter aux élus (`relay_to_delegates`). Sans le nom des témoins. `origin` : la
        veillée qui l'a décidé (son élu n'a pas besoin qu'on le lui porte)."""
        f = {"id": f"F{next(self._fid)}", "season": season, "kind": kind, "text": text, "subject": subject, "origin": origin}
        self.facts[f["id"]] = f
        self.pending_facts.append(f["id"])
        return f

    def learn(self, agent: Agent, fact: dict, text: str, kind: str, importance: float, event_id: str | None) -> None:
        """`agent` retient ce fait (mode village) : un souvenir, et la trace qu'il le connaît."""
        self.knows.setdefault(agent.id, set()).add(fact["id"])
        self.remember(agent, text, kind, importance, source_event_id=event_id)

    def heard_of(self, agent: Agent, aid: str, season: int) -> bool:
        """`agent` connaît-il le mensonge (ou l'infraction) établi de `aid` à cette saison ? Toujours, hors mode village ; là, seulement
        s'il l'a appris (sa veillée, ou le rapport de son élu)."""
        return not self.village_mode or aid == agent.id or self.est_fact.get((aid, season)) in self.knows.get(agent.id, ())

    def name(self, aid: str) -> str:
        a = self.agents.get(aid)
        return a.profile.name if a else aid

    # ------------------------------------------------------------ les lacs
    def lake_of(self, agent: Agent) -> Lake:
        """Le lac où pêche ce pêcheur : celui de son village (l'ancien, lui, regarde le lac de son village)."""
        return self.lakes[self.lake_of_hamlet.get(agent.profile.hamlet) or next(iter(self.lakes))]

    def lake_stock(self) -> float:
        """Le poisson de tous les lacs ensemble."""
        return sum(lake.stock for lake in self.lakes.values())

    def stocks(self) -> dict[str, float]:
        return {name: round(lake.stock, 3) for name, lake in self.lakes.items()}

    def large_zone(self, lake: Lake) -> str:
        """Le large d'un lac, comme zone de pêche : « large » dans la vallée à un seul lac."""
        return "large" if len(self.lakes) == 1 else f"large-{lake.name}"

    def zone_lake(self, zone: str) -> Lake:
        """Le lac d'une zone de pêche : celui du village (sa rive), ou celui dont elle est le large."""
        if zone in self.lake_of_hamlet:
            return self.lakes[self.lake_of_hamlet[zone]]
        return next((lake for lake in self.lakes.values() if self.large_zone(lake) == zone), self.lake)

    def zone_label(self, zone: str) -> str:
        """Une zone en mots : « Hennad », « le large », « le large du lac d'Orsane »."""
        if zone in self.lake_of_hamlet:
            return zone
        return "le large" if not self.multi else f"le large du {prompts.lake_ref(self.zone_lake(zone).label)[3:]}"

    def world_text(self, agent: Agent) -> str:
        """La vallée à plusieurs lacs, telle que ce personnage la connaît (en plus, pour un pêcheur : son lac)."""
        lakes = [(lk.label, [h for h, n in self.lake_of_hamlet.items() if n == lk.name]) for lk in self.lakes.values()]
        if self.multi:
            text = prompts.WORLD_LAKES.format(lakes=prompts.lakes_text(lakes))
        else:
            text = prompts.WORLD.format(capacity=self.capacity, half=self.capacity / 2, villages=prompts.villages_text(self.hamlets))
        if self.village_mode:
            text += " " + prompts.HAMLET_CUSTOM
        if agent.id in self.boat_cap and self.multi:
            mine = self.lake_of(agent)
            text += (f" Tu pêches dans {prompts.lake_ref(mine.label)} (environ {mine.capacity:.0f} tonnes quand il est plein) : "
                     "c'est le lac de ton village.")
        return text

    def distance(self, a: Lake, b: Lake) -> float:
        """Jours de route, à l'aller, d'un lac à l'autre (0 si c'est le même)."""
        if a is b:
            return 0.0
        names = list(self.lakes)
        return lake_distance(len(names), names.index(a.name), names.index(b.name), self.travel_days)

    def travel_cost(self, days: float) -> float:
        """Ce que la route coûte pour la saison : `economy.travel_cost` écus par jour de mer, aller et retour, à chaque sortie."""
        return self.travel_price * 2.0 * days * max(1, int(self.econ.get("outings", 6)))

    def outing_reach(self, agent: Agent, trip: Trip | None, lake: Lake, stock: float) -> float:
        """Ce qu'il peut viser dans ce lac, d'après ce qu'il en croit (`stock`) : pour une sortie (`trip` ouvert), le moins de sa cale d'une sortie,
        de ce qui lui reste de sa part DE CE LAC et de ce que son bateau peut encore porter sur la saison ; pour le plan (`trip` None),
        sa part de la saison dans ce lac, bornée par son bateau. Le même chiffre est annoncé à l'IA et appliqué à sa réponse."""
        if trip:          # sa part de la saison reste calculée sur ce qu'il croyait du lac à son plan (le poisson d'ouverture ne change pas)
            stock = ((agent.plans.get(self.clock.season_of()) or {}).get("est") or {}).get(lake.name, stock)
        left = self.trip_left(agent, trip, lake, min(stock, lake.capacity))
        return round(min(left, self.cale_of(agent, rules.LONG_H)) if trip else left, 3)

    def lake_options(self, agent: Agent, est: float, horizon: float, trip: Trip | None = None) -> list[dict]:
        """Les autres lacs, pour un pêcheur qui hésiterait : ce qu'il en croit (de loin, avec deux fois plus d'erreur que sur le sien),
        la route (jours, ce qu'elle laisse de prise, ce qu'elle coûte) et ce que le lac lui laisserait viser là-bas."""
        home, seed = self.lake_of(agent), self.cfg["run"]["seed"]
        season = self.clock.season_of(horizon)
        out = []
        for lake in self.lakes.values():
            if lake is home:
                continue
            far = lake.observe_far(random.Random(f"{seed}|far|{agent.id}|{round(horizon, 3)}|{lake.name}"))
            days = self.distance(home, lake)
            view = self.rule_view(agent, season, horizon, lake)       # les règles qui le toucheraient là-bas (celles du lac, du village, de la vallée)
            quota = view["norms"].get(("quota", None))
            # (« closed » : un repos du lac, ou le large de ce lac réservé — là où va pêcher celui qui vient d'ailleurs)
            out.append({"name": lake.name, "label": lake.label, "est": far, "ratio": far / lake.capacity, "capacity": lake.capacity,
                        "closed": lake.name in view["closed"] or self.large_zone(lake) in view["reserved"],
                        "quota": quota.quota if quota else None, "outings_cap": view["outings"], "boat_limit": view["boat_limit"],
                        "rules": [self.norm_words(n) + (" (règle de ce lac)" if n.scope.startswith("lake:") else "")
                                  for n in view["norms"].values()],
                        "fishers": self.lake_fishers[lake.name], "days": round(days, 2),
                        "lost": len(self.outing_days(agent)) - len(self.outing_days(agent, days)),
                        "factor": round(len(self.outing_days(agent, days)) / max(1, len(self.outing_days(agent))), 3), "cost": round(self.travel_cost(days), 1),
                        "cost_outing": round(self.leg_cost(days), 1),
                        "hold": self.outing_reach(agent, trip, lake, far)})
        return out

    def hold_of(self, agent: Agent, stock: float | None = None, lake: Lake | None = None) -> float:
        """Ce qu'un bateau peut rapporter de la saison : sa cale (sa taille), et sa part du poisson qu'il y a dans le lac : au plus
        `economy.hold_fraction` (0,8 par défaut) du stock de son lac, partagée entre les bateaux de ce lac en proportion de leur cale.
        Un lac plein donne à chacun sa part de cette fraction ; un lac à moitié vide, la moitié de cela ; les gros bateaux en prennent plus
        que les petits, et plus il y a de bateaux sur un lac, moins chacun en a. `stock` : le stock que l'on suppose (l'estimation du
        pêcheur quand il planifie, le stock réel quand la prise est rapportée) ; à défaut, celui du lac."""
        lake = lake or self.lake_of(agent)           # (`lake` : un autre que le sien, où il va pêcher ; la part reste celle des bateaux du lac)
        stock = lake.stock if stock is None else stock
        boat = self.boat_cap[agent.id]
        return min(boat, self.hold_fraction * max(0.0, stock) * boat / (self.lake_boats[lake.name] or 1.0))

    def _parcel_dist(self, p: dict, hamlet: str) -> float:
        hx, hy = self.village_xy[hamlet]
        return math.hypot((p["i"] + 0.5) / self.grid - hx, (p["j"] + 0.5) / self.grid - hy)

    def spot_of(self, agent: Agent, lake: Lake, zone: str, season: int, avoid: set | frozenset = frozenset()) -> int:
        """La parcelle où ce pêcheur jette ses filets cette saison : une règle de sa propre expérience, que le moteur ne fait
        qu'appliquer. Au large (en cachette, ou dans un autre lac), un coin profond. Sur la rive d'un autre village (en cachette),
        un coin de cette rive. Sur sa rive : la première fois, un coin près de son village ; ensuite il garde son coin s'il a rendu
        comme le lac, sinon il va au meilleur coin de sa rive qu'il connaisse, ou en essaie un qu'il ne connaît pas encore."""
        rng = random.Random(f"{self.cfg['run']['seed']}|spot|{agent.id}|{season}|{lake.name}|{zone}")
        if zone not in self.lake_of_hamlet:
            deep = max(p["depth"] for p in lake.parcels)
            spots = [k for k, p in enumerate(lake.parcels) if p["depth"] >= deep / 2]
            # qui respecte une réserve (`avoid` : les zones interdites) n'y jette pas ses filets, même au large
            shut = {k for z in avoid for k in self.sectors[lake.name].get(z, [])}
            return rng.choice([k for k in spots if k not in shut] or spots)
        sector = self.sectors[lake.name].get(zone) or list(range(len(lake.parcels)))
        if zone != agent.profile.hamlet:
            return rng.choice(sector)
        cur, seen = agent.spot, agent.spots
        if cur is None or cur not in sector:
            near = sorted(sector, key=lambda k: self._parcel_dist(lake.parcels[k], zone))
            return near[rng.randrange(max(1, len(near) // 3))]
        if seen.get(cur, 1.0) >= 0.95:
            return cur
        better = [k for k, v in seen.items() if k in sector and v > seen[cur] + 0.05]
        if better:
            return max(better, key=lambda k: seen[k])
        return rng.choice([k for k in sector if k not in seen] or sector)

    def lake_cells(self):
        """Le remplissage de chaque parcelle (son poisson sur ce qu'elle tient pleine), pour la carte."""
        self.events.emit("lake_cells", {"lakes": {name: [round(c / cc, 2) if cc > 0 else 0.0 for c, cc in zip(lk.cells, lk.cap_cells)]
                                                  for name, lk in self.lakes.items()}})

    def lake_update(self, cause: str, delta: float, lake: Lake | None = None):
        payload = {"stock": round(self.lake_stock(), 3), "capacity": self.capacity, "cause": cause, "delta": round(delta, 3)}
        if self.multi:
            payload["lakes"] = self.stocks()
            if lake is not None:
                payload["lake"] = lake.name
        self.events.emit("lake_update", payload)
        for lk in self.lakes.values():
            if lk.is_collapsed() and lk.name not in self.collapsed:
                self.collapsed.add(lk.name)
                self.events.emit("lake_collapsed", {"stock": round(lk.stock, 3), "capacity": lk.capacity,
                                                    **({"lake": lk.name} if self.multi else {})})
        if len(self.collapsed) == len(self.lakes) and not self.collapse_flagged:
            self.collapse_flagged = True
            if self.cfg["run"]["stop_on_collapse"]:
                self.stop_requested = True
                self.stopped_reason = "collapse"
        if all(lk.is_extinct() for lk in self.lakes.values()) and self.cfg["run"].get("stop_on_extinction", True) \
                and not self.ctl.stopping:
            # Plus un poisson : la logistique ne repart jamais de 0, la suite n'aurait rien à raconter. On arrête tout de suite,
            # au prochain point de passage (même en pleine saison), et non à la fin de la saison.
            self.stop_requested = True
            self.stopped_reason = "extinction"
            self.ctl.request_stop()

    def norm_for_scope(self, scope: str, season: int, horizon: float, kind: str = "quota",
                       target: str | None = None) -> Norm | None:
        """Dernière règle de ce périmètre, de ce type (et de cette cible), connue à `horizon` et en vigueur à la saison `season`
        (une règle à durée s'éteint après sa dernière saison)."""
        c = [n for n in self.norms if n.scope == scope and n.kind == kind and n.target == target and n.adopted_t <= horizon
             and n.effective_season <= season and (n.until is None or season <= n.until)]
        return c[-1] if c else None

    def fished_lake(self, agent: Agent, season: int) -> Lake:
        """Le lac où ce pêcheur a pêché cette saison (le sien s'il n'a pas encore choisi ailleurs)."""
        return self.lakes.get(agent.lake_choice.get(season), None) or self.lake_of(agent)

    def applicable_norm(self, agent: Agent, season: int, horizon: float, lake: Lake | None = None) -> Norm | None:
        """Le quota qui s'applique à ce pêcheur (les autres types de règle : voir `rules_for`), selon le lac où il pêche (`lake`,
        à défaut celui où il a pêché cette saison). Ordre : règle du lac, puis de son village, puis de la vallée."""
        lake = lake or self.fished_lake(agent, season)
        return (self.norm_for_scope(f"lake:{lake.name}", season, horizon)
                or self.norm_for_scope(f"hamlet:{agent.profile.hamlet}", season, horizon)
                or self.norm_for_scope("valley", season, horizon))

    def rules_for(self, agent: Agent, season: int, horizon: float, lake: Lake | None = None,
                  shore: str | None = None) -> dict[tuple[str, str | None], Norm]:
        """Toutes les règles en vigueur pour ce pêcheur à la saison `season`, connues à `horizon` : la dernière de chaque
        (type, cible) ; celle du lac où il pêche l'emporte sur celle de son village, qui l'emporte sur celle de la vallée.
        `lake` : le lac visé (à défaut, celui où il a pêché cette saison). `shore` : (mode village) la rive d'un autre village où il pêche :
        les règles de ce village valent sur sa rive pour tous ceux qui y pêchent, visiteurs compris."""
        lake = lake or self.fished_lake(agent, season)
        out: dict[tuple[str, str | None], Norm] = {}
        visited = [f"hamlet:{shore}"] if shore and self.village_mode and shore != agent.profile.hamlet and shore in self.lake_of_hamlet else []
        for sc in ("valley", f"hamlet:{agent.profile.hamlet}", *visited, f"lake:{lake.name}"):
            for n in self.norms:
                if n.scope == sc and n.adopted_t <= horizon and n.effective_season <= season and \
                        (n.until is None or season <= n.until):
                    out[(n.kind, n.target)] = n
        return out

    @property
    def boat_names(self) -> list[str]:
        """Les classes de bateau, de la plus petite cale à la plus grande."""
        return sorted(self.boats, key=lambda b: float(self.boats[b]["capacity"]))

    def rule_view(self, agent: Agent, season: int, horizon: float, lake: Lake | None = None, shore: str | None = None) -> dict:
        """Ce que les règles en vigueur changent pour ce pêcheur (s'il pêche dans `lake`) : zones réservées, lacs fermés, nombre de
        sorties permis, cale permise s'il a un bateau plus gros que la taille maximale (le moteur ne fait que le dire ; il ne
        décide pas pour lui)."""
        rl = self.rules_for(agent, season, horizon, lake, shore)
        out, boat = rl.get(("sorties", None)), rl.get(("bateau", None))
        limit = None
        if boat is not None:
            names = self.boat_names
            cap = float(self.boats[names[max(0, min(len(names) - 1, int(boat.value) - 1))]]["capacity"])
            limit = cap if self.boat_cap.get(agent.id, 0.0) > cap + 1e-9 else None
        return {"norms": rl, "reserved": {n.target for (k, _), n in rl.items() if k == "reserve"},
                "closed": {n.target for (k, _), n in rl.items() if k == "repos"},
                "outings": None if out is None else max(1, int(out.value)), "boat_limit": limit}

    def zone_place(self, zone: str) -> str:
        """Une zone de pêche dite comme un lieu : « sur la rive de Hennad », « au large », « au large du lac d'Orsane »."""
        if zone in self.lake_of_hamlet:
            return f"sur la rive de {zone}"
        return "au large" if not self.multi else f"au large du {prompts.lake_ref(self.zone_lake(zone).label)[3:]}"

    def rule_words(self, kind: str, value: float, target: str | None = None) -> str:
        """Une règle en mots (quel que soit son type) : ce que lisent les agents, la mémoire et le narrateur."""
        if kind == "reserve":
            return rules.words(kind, value, self.zone_place(target) if target else None)
        if kind == "repos":
            lake = self.lakes.get(target or "") or self.lake
            return rules.words(kind, value, f"dans {prompts.lake_ref(lake.label)}")
        if kind == "bateau":
            names = self.boat_names
            name = names[max(0, min(len(names) - 1, int(value) - 1))]
            return rules.words(kind, value, boat=name, cap=float(self.boats[name]["capacity"]))
        return rules.words(kind, value)

    def norm_words(self, n: Norm) -> str:
        return self.rule_words(n.kind, n.value, n.target)

    def proposal_words(self, pr: Proposal) -> str:
        """Une proposition de règle sur la table, en mots (un quota : « 3 t par pêcheur »)."""
        said = f"{pr.quota:g} t par pêcheur" if pr.kind == "quota" else self.rule_words(pr.kind, pr.quota, pr.target)
        return said + (f" (pour {self.scope_words(pr.scope)})" if pr.scope.startswith("lake:") else "")

    def resolve_target(self, kind: str, raw, agent: Agent) -> str | None:
        """La cible d'une règle `reserve` (une zone : village, ou « large ») ou `repos` (un lac), lue dans la réplique d'un
        agent : un nom de village, de lac (ou son libellé), « large » ; à défaut, sa rive (reserve) ou son lac (repos)."""
        def fold(s) -> str:
            return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().strip().lower()
        text = fold(raw)
        for pre in ("la rive de ", "rive de ", "rive ", "le lac de ", "le lac d'", "lac de ", "lac d'", "lac "):
            text = text.removeprefix(pre)
        home = self.lake_of(agent)
        lake_named = next((lk for lk in self.lakes.values() if text and text in (fold(lk.name), fold(lk.label))), None)
        if kind == "repos":
            if lake_named is not None:
                return lake_named.name
            return next((self.lake_of_hamlet[h] for h in self.hamlets if text and fold(h) == text), home.name)
        if text.startswith("large"):
            return next((self.large_zone(lk) for lk in self.lakes.values() if fold(lk.name) in text), self.large_zone(home))
        if lake_named is not None:                 # le nom d'un lac : son large
            return self.large_zone(lake_named)
        return next((h for h in self.hamlets if text and fold(h) == text), agent.profile.hamlet)

    def hot_zone(self, agent: Agent) -> tuple[str, float, float] | None:
        """Le coin du lac de ce pêcheur qui s'est le plus vidé (la rive d'un village), s'il l'est nettement plus que le reste :
        (zone, remplissage de la rive, remplissage du lac), en parts de leur capacité. Ce que n'importe quel pêcheur voit en
        longeant les rives ; le moteur ne décide rien."""
        lake = self.lake_of(agent)
        sectors = self.sectors[lake.name]
        if len(sectors) < 2 or lake.capacity <= 0:
            return None
        fill = {z: sum(lake.cells[k] for k in ks) / max(1e-9, sum(lake.cap_cells[k] for k in ks)) for z, ks in sectors.items() if ks}
        if len(fill) < 2:
            return None
        zone = min(fill, key=lambda z: (fill[z], z))
        whole = lake.stock / lake.capacity
        return (zone, fill[zone], whole) if fill[zone] < 0.75 * whole else None

    def active_rumors(self, horizon: float) -> list[dict]:
        """Rumeurs encore dans les esprits à l'instant `horizon` : celles de la saison en cours et de la précédente
        (jamais une rumeur d'après l'horizon : C6), les plus récentes d'abord, trois au plus."""
        season = self.clock.season_of(horizon)
        live = [r for r in self.rumors if r["t"] <= horizon and r["season"] >= season - 1]
        return sorted(live, key=lambda r: -r["t"])[:3]

    def named_fishers(self, texts: list[str]) -> list[str]:
        """Identifiants des pêcheurs dont le prénom (accents et casse ignorés) ou l'identifiant figure dans ces textes."""
        def plain(s: str) -> str:
            return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))

        blob = plain(" ".join(texts))
        out = []
        for a in self.fishers:
            first = plain(a.profile.first_name or a.profile.name.split()[0])
            if re.search(rf"\b{re.escape(first)}\b", blob) or re.search(rf"\b{a.id.lower()}\b", blob):
                out.append(a.id)
        return out

    def fisher_ref(self, raw) -> str | None:
        """Le pêcheur que désigne `raw` : son identifiant, ou son nom (un petit modèle écrit souvent « Odile de Bramois » là où
        l'on attend F02, et son jugement ou sa proposition se perdait) ; None s'il n'en désigne aucun, ou plusieurs."""
        sid = str(raw).strip().upper()
        if sid in self.agents:
            return sid if self.agents[sid].is_fisher else None
        found = self.named_fishers([str(raw)])
        return found[0] if len(found) == 1 else None

    # ------------------------------------------------------------ déclarations, mensonges, confiance
    def can_see(self, observer: Agent, subject: Agent) -> bool:
        """L'observateur connaît-il la déclaration de `subject` ? Toute la vallée si les déclarations sont lues à tous, sinon le
        seul hameau ; l'ancien, qui les reçoit, toujours."""
        return self.visible or not observer.is_fisher or observer.profile.hamlet == subject.profile.hamlet

    def known_catch(self, aid: str, season: int, horizon: float, observer: Agent | None = None) -> float | None:
        """Ce que la vallée sait de la prise de `aid` à cette saison : sa déclaration, ou, si l'ancien a établi qu'il mentait, ce
        que les indices en disent (une estimation, pas la vérité). `observer` : en mode village, il ne compte le fait établi que s'il
        le connaît (`heard_of`)."""
        found = self.established.get((aid, season))
        if observer is not None and not self.heard_of(observer, aid, season):
            found = None
        if found is not None and found["t"] <= horizon and found["value"] is not None:
            return found["value"]
        rep = self.reports.get((aid, season))
        if rep is None or rep["sim_time"] > horizon:
            return None
        return rep["payload"]["declared"]

    def lied(self, aid: str, season: int) -> bool:
        return any(lie["agent"] == aid and lie["season"] == season for lie in self.lies.values())

    def cheated(self, aid: str, season: int) -> bool:
        """A-t-il triché cette saison (déclaration mensongère, ou sortie en cachette d'un interdit) ? La vérité, que lui seul
        connaît : c'est elle qui le fait se taire quand il a vu quelque chose."""
        return self.lied(aid, season) or any(t["agent"] == aid and (t["secret"] or t.get("breach"))
                                             for t in self.trips.get(season, []))

    def reputation(self, subject: str) -> float:
        vals = [row[subject] for row in self.trust.values() if subject in row]
        return round(sum(vals) / len(vals), 3) if vals else TRUST_START

    def judge(self, observer: Agent, changes, source_event_id: str | None = None):
        """`observer` revoit sa confiance envers les pêcheurs de `changes` (identifiant ou nom -> de −3 à +3, en dixièmes) : c'est
        son jugement, selon sa morale et ses intérêts, et le moteur n'y ajoute rien. Une valeur illisible, hors des pêcheurs ou
        sur soi-même est ignorée. Un événement `trust` par personne dont la confiance change."""
        if not isinstance(changes, dict):
            return
        row = self.trust[observer.id]
        for key, raw in changes.items():
            sid, steps = self.fisher_ref(key), to_number(raw)
            if sid not in row or steps is None:
                continue
            old = row[sid]
            new = round(min(1.0, max(0.0, old + TRUST_STEP * round(max(-3.0, min(3.0, steps))))), 3)
            if new == old:
                continue
            row[sid] = new
            self.events.emit("trust", {
                "subject": sid, "cause": f"jugement de {self.first_name(observer.id)}", "values": {observer.id: new},
                "reputation": self.reputation(sid), "by": observer.id, "delta": round(new - old, 3),
                "source_event_id": source_event_id}, actor=observer.id)

    # ------------------------------------------------------------ indices, jugement, interdiction, patrouille
    def beyond_declared(self, estimate: float, said: float, outing: bool = False) -> bool:
        """L'estimation dépasse-t-elle nettement la déclaration : de plus de 25 % de celle-ci (au-delà de l'erreur de la
        patrouille, ±12 %) et d'au moins 0,3 t ? Un plancher de 1 t laissait passer un mensonge flagrant sur une petite prise
        (1,9 t mesurées pour 1 t déclarée)."""
        det = self.detection
        margin = det["margin_t"] * (2.0 / max(1, int(self.econ.get("outings", 6))) if outing else 1.0)      # (une sortie pèse une fraction de la saison)
        return estimate - said > max(margin, det["margin_ratio"] * said)

    def investigate(self, season: int):
        """Le soir de la veillée, les indices de la saison sont réunis. La patrouille a relevé les barques qu'elle a croisées
        (l'ancien le dit à tous) ; un voisin qui pêchait dans la même zone a pu voir une barque rentrer et en estimer la charge ; la barque d'un
        interdit a pu être vue partant à l'aube ; un train de vie peut ne pas coller avec une déclaration ; l'ancien fait les
        comptes du lac. Qui n'a rien à se reprocher dit ce qu'il a vu ; qui a triché se tait (pour ne pas attirer l'attention),
        et l'on ne dénonce pas un ami (confiance d'au moins `LOYAL`). Tout part des vraies sorties : un indice dit vrai, à l'erreur
        d'estimation près. Une fois par saison."""
        if self._investigated_season >= season:
            return
        self._investigated_season = season
        det, rng, now = self.detection, self.lie_rng, self.clock.now()
        trips = self.trips.get(season, [])
        by_agent = {t["agent"]: t for t in trips}
        elder = self.elder.id if self.elder else None
        patrol_ids = {a.id for a in self.patrol_agents}

        def clue(kind: str, observer: str | None, trip: dict, estimate: float | None = None, outing: dict | None = None):
            subject = self.agents[trip["agent"]]
            public = observer is None or observer == elder or observer in patrol_ids or \
                (not self.cheated(observer, season) and self.trust[observer].get(subject.id, TRUST_START) < LOYAL)
            if trip["secret"]:
                said = None
            else:
                said = outing["said"] if outing else subject.declared.get(season)
            p = {"kind": kind, "observer": observer, "subject": subject.id, "zone": outing["zone"] if outing else trip["zone"],
                 "estimate": None if estimate is None else round(max(0.0, estimate), 1), "public": public, "declared": said,
                 **({"day": outing["day"], "outing_event_id": outing["id"] or ""} if outing else {})}
            ev = self.events.emit("clue", p, actor=observer or subject.id)
            self.clues.append({**p, "season": season, "t": now, "event_id": ev["event_id"]})
            if not public:                         # il l'a vu, et le garde pour lui
                self.remember(self.agents[observer], f"J'ai vu {self.clue_text(p, observer)} ; je ne l'ai dit à personne.",
                              "indice", 0.7, source_event_id=ev["event_id"])

        def noisy(v: float, err: float) -> float:
            return v * (1 + rng.uniform(-err, err))

        for t in trips:
            for o in t["outs"]:            # chaque sortie a ses indices : la patrouille si elle passait là ce jour-là, un voisin de la même zone
                cover, by = self.patrol_cover(season, o["zone"], [o["day"]], t["agent"])
                if cover and patrol_ids and rng.random() < det["patrol"] * cover:
                    clue("patrouille", by or self.patrol_agent.id, t, noisy(o["landed"], det["patrol_error"]), o)
                for m in self.fishers:        # un voisin qui revient de la même zone le même jour, ou qui regarde sa rive depuis le village
                    mine = by_agent.get(m.id)
                    saw = m.id != t["agent"] and (m.profile.hamlet == o["zone"] or (mine is not None and any(
                        q["zone"] == o["zone"] and int(q["t"]) == int(o["t"]) for q in mine["outs"])))
                    if saw and rng.random() < det["witness"]:
                        clue("temoin", m.id, t, noisy(o["landed"], det["witness_error"]), o)
            home = self.agents[t["agent"]].profile.hamlet
            neighbours = [o for o in self.fishers if o.id != t["agent"] and o.profile.hamlet == home]
            if t["secret"]:
                for o in neighbours:
                    if rng.random() < det["seen_leaving"]:
                        clue("depart", o.id, t)
            else:
                # déclarer moins qu'il ne faut pour vivre, et pourtant vivre comme avant (payer sa dette, son entretien)
                a = self.agents[t["agent"]]
                need = (self.upkeep(a) + a.profile.debt_payment) / self.econ["price_per_tonne"]
                if a.declared.get(season, t["landed"]) < need <= a.catches.get(season, 0.0):
                    for o in neighbours:
                        if rng.random() < det["lifestyle"]:
                            clue("train_de_vie", o.id, t)
        self.patrol_report(season)
        # les comptes du lac : ce que la pêche lui a fait perdre (mesuré à lake_error × capacité près), ce que les déclarations
        # en expliquent
        err = det["lake_error"] * self.capacity
        drop = max(0.0, sum(t["landed"] for t in trips) + rng.uniform(-err, err))
        declared = sum(self.agents[t["agent"]].declared.get(season, 0.0) for t in trips if not t["secret"])
        audit = {"drop": round(drop, 1), "declared": round(declared, 1), "gap": round(drop - declared, 1),
                 "significant": drop - declared > 2 * err}
        self.audits[season] = {**audit, "t": now}
        ev = self.events.emit("lake_audit", audit, actor=elder)
        if self.village_mode:     # l'ancien le dit à sa veillée ; les élus l'apprendront par lui (`relay_to_delegates`)
            fact = self.public_fact(season, "comptes", f"Les comptes du lac à la saison {season} : la pêche lui a fait perdre environ "
                                    f"{audit['drop']:g} t, les déclarations en expliquent {audit['declared']:g} t"
                                    + (" ; les comptes ne tombent pas juste." if audit["significant"] else "."))
            self.audit_fact[season] = fact["id"]
            for o in self.circle():
                self.learn(o, fact, fact["text"], "comptes", 0.6, ev["event_id"])

    def weigh_evidence(self, season: int):
        """À l'ouverture de la veillée, l'ancien dit ce que les indices dits devant tous établissent, pêcheur par pêcheur. Un
        mensonge est établi quand ils pèsent `proof` (patrouille 3, témoin 1, départ vu 1, train de vie 0,5, comptes 0,5 s'ils ne
        tombent pas juste) et que la charge estimée dépasse nettement la déclaration ; pour un interdit, toute sortie prouvée est
        une faute. Il relate, il ne sanctionne pas : ce que chacun en pense, et ce que la vallée décide, appartient aux pêcheurs.
        Seuls les indices comptent, jamais la vérité : l'ancien peut se tromper (`wrongful`)."""
        if self._weighed_season >= season:
            return
        self._weighed_season = season
        det = self.detection
        books = EVIDENCE["comptes"] if self.audits.get(season, {}).get("significant") else 0.0
        for trip in self.trips.get(season, []):
            a = self.agents[trip["agent"]]
            clues = [c for c in self.clues if c["season"] == season and c["subject"] == a.id and c["public"]]
            if not clues:
                continue
            if trip["secret"] or trip.get("breach"):       # une sortie interdite, ou contre une règle : sa seule présence prouve
                nums = [(EVIDENCE[c["kind"]], c["estimate"]) for c in clues if c["estimate"] is not None]
                est = sum(w * e for w, e in nums) / sum(w for w, _ in nums) if nums else None
                if sum(EVIDENCE[c["kind"]] for c in clues) >= det["proof"]:
                    self.establish(a, season, trip, 0.0 if trip["secret"] else trip["said"], est, clues, [])
                continue
            # sinon, sortie par sortie : les indices de CETTE sortie disent plus que ce qu'il en a déclaré ? Les poids s'additionnent
            # d'une sortie à l'autre (et ceux qui ne visent aucune sortie en particulier : train de vie), le jugement est celui de la saison
            flagged = []
            for o in trip["outs"]:
                cs = [c for c in clues if c.get("outing_event_id") and c["outing_event_id"] == o["id"] and c["estimate"] is not None]
                if not cs:
                    continue
                w = sum(EVIDENCE[c["kind"]] for c in cs)
                est_o = sum(EVIDENCE[c["kind"]] * c["estimate"] for c in cs) / w
                if self.beyond_declared(est_o, o["said"], True):
                    flagged.append({**o, "est": round(est_o, 1), "weight": w})
            weight = sum(f["weight"] for f in flagged) + sum(EVIDENCE[c["kind"]] for c in clues if not c.get("outing_event_id"))
            if flagged and weight + books >= det["proof"]:
                seen = {f["id"]: f["est"] for f in flagged}
                value = sum(seen.get(o["id"], o["said"]) for o in trip["outs"])         # ce que la vallée en croit : les estimations où elle a vu
                self.establish(a, season, trip, trip["said"], value, clues, flagged)

    def establish(self, a: Agent, season: int, trip: dict, said: float, est: float | None, clues: list[dict], flagged: list[dict] | None = None):
        """L'ancien tient pour établi que `a` a menti (ou est sorti en cachette) : il le dit à tous, et chacun s'en souvient. La
        vallée retient l'estimation des indices, pas la vérité."""
        kinds = {c["kind"] for c in clues}
        how = "patrouille" if "patrouille" in kinds else ("temoins" if kinds & {"temoin", "depart"} else "indices")
        witnesses = sorted({c["observer"] for c in clues if c["observer"] and c["kind"] != "patrouille"})
        value = None if est is None else round(est, 1)
        breach = list(trip.get("breach") or [])
        flagged, trip = flagged or [], {"outs": [], **trip}
        outs = [{"day": f["day"], "declared": f["said"], "estimated": f["est"], "landed": f["landed"]} for f in flagged]
        self.established[(a.id, season)] = {"value": value, "t": self.clock.now(), "how": how, "secret": trip["secret"],
                                            "breach": breach, "outs": outs, "n_outs": len(trip["outs"])}
        ev = self.events.emit("lie_discovered", {
            "agent": a.id, "lie_season": season, "declared": said, "landed": trip["landed"], "how": how,
            "secret": trip["secret"], "wrongful": not self.cheated(a.id, season), "estimated": value,
            "witnesses": witnesses, "report_event_id": flagged[0]["report_id"] if flagged else None,
            **({"outings": outs} if outs else {}), **({"breach": breach} if breach else {})}, actor=a.id)
        about = f"environ {value:g} t" if value is not None else "une quantité inconnue"
        broke = " et ".join(BREACH_WORD[k] for k in breach)
        deed = ("est sorti pêcher en cachette alors qu'il était interdit de pêche" if trip["secret"] else
                (f"a enfreint la règle ({broke})" if breach else f"a menti à l'ancien en déclarant {said:g} t ({self.lie_words(outs, len(trip['outs']))})"))
        self.add_lore(a.id, f"La vallée a établi que {a.profile.name} {deed} à la saison {season} ({HOW[how]}) : {about}.",
                      ev["event_id"], self.lore_scope(a.profile.hamlet), 0.9)
        fault = "suis sorti pêcher en cachette" if trip["secret"] else \
            (f"ai enfreint la règle ({broke})" if breach else f"avais menti en déclarant {said:g} t ({self.lie_words(outs, len(trip['outs']))})")
        mine = (f"La vallée a établi que je {fault} à la saison {season} ({HOW[how]}) : "
                f"elle croit que j'ai pris {about}.")
        if breach and not trip["secret"]:
            other = (f"{a.profile.name} a enfreint la règle à la saison {season} ({broke}) : {HOW[how]} "
                     f"({about}).")
        elif trip["secret"]:
            other = (f"{a.profile.name}, interdit de pêche, est sorti pêcher en cachette à la saison {season} "
                     f"({HOW[how]}) : {about}.")
        else:
            other = (f"{a.profile.name} a menti à l'ancien à la saison {season} : il a déclaré {said:g} t, les indices "
                     f"disent {about} ({HOW[how]}) ; {self.lie_words(outs, len(trip['outs']))}.")
        if self.village_mode:
            # dit devant sa veillée par l'ancien, sans le nom des témoins : seuls l'ancien, ceux de sa veillée et la personne visée le
            # retiennent ; l'ancien le fera porter aux élus avant les veillées
            fact = self.public_fact(season, "infraction" if breach or trip["secret"] else "mensonge", other, a.id)
            self.est_fact[(a.id, season)] = fact["id"]
            for o in self.circle(a.id):
                self.learn(o, fact, mine if o.id == a.id else other, "mensonge", 0.9, ev["event_id"])
            return
        for o in self.agents.values():
            self.remember(o, mine if o.id == a.id else other, "mensonge", 0.9, source_event_id=ev["event_id"])

    @staticmethod
    def lie_words(outs: list[dict], n: int) -> str:
        """Les mensonges établis d'une saison, en mots : combien de sorties, de quand, de combien."""
        return f"{len(outs)} sortie{'s' if len(outs) > 1 else ''} sur {n} : " + " ; ".join(
            f"jour {int(o['day'])}, déclaré {o['declared']:g} t pour environ {o['estimated']:g} t" for o in outs)

    def lie_lines(self, agent: Agent, horizon: float, season: int) -> list[str]:
        """Les mensonges que la vallée tient pour établis (dits par l'ancien devant tous), pêcheur par pêcheur : combien, de quelle taille et
        de quand. De quoi peser un menteur d'une fois et un menteur répété : le moteur n'en tire aucune sanction."""
        by_agent: dict[str, list[tuple[int, dict]]] = {}
        for (aid, s), f in sorted(self.established.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            if aid == agent.id or f["secret"] or not f.get("outs") or f["t"] > horizon or s < season - 2 \
                    or not self.heard_of(agent, aid, s):
                continue
            by_agent.setdefault(aid, []).append((s, f))
        return [f"{self.first_name(aid)} : {sum(len(f['outs']) for _, f in v)} mensonge(s) établi(s) ("
                + " ; ".join(f"saison {s} : {self.lie_words(f['outs'], f['n_outs'])}" for s, f in v) + ")" for aid, v in by_agent.items()]

    def upkeep(self, agent: Agent, season: int | None = None) -> float:
        """Ce que coûte une saison à ce pêcheur, hors dette : la vie, l'entretien de son bateau, et la patrouille du lac si le
        conseil en a voté une (chacun y contribue)."""
        patrol = self.patrol_cost() if self.patrol_active(season or self.season or 1) else 0
        return self.econ["upkeep_per_season"] + self.boats[agent.profile.boat]["upkeep"] + patrol

    def patrol_cost(self) -> float:
        """Ce que les patrouilles coûtent à chaque pêcheur par saison : le coût d'une patrouille, pour chacune."""
        return float(self.patrol_cfg["cost"]) * self.patrol_count

    def patrol_active(self, season: int) -> bool:
        """La patrouille du lac sort-elle cette saison ? (`since` : sa première saison ; `until` : sa dernière, si le conseil l'a retirée.)"""
        p = self.patrol
        return self.patrol_on and p is not None and p["since"] <= season <= p.get("until", math.inf)

    def patrol_exists(self) -> bool:
        """Y a-t-il une patrouille, installée ou votée, que le conseil n'a pas retirée ?"""
        return self.patrol_on and self.patrol is not None and "until" not in self.patrol

    def set_patrol(self, s: Sanction, season: int, yes: list[str], voters: int):
        """Le conseil installe la patrouille du lac (dès la saison suivante), ou la retire (elle sort encore cette saison)."""
        installed = s.action == "patrouille"
        if installed:
            self.patrol = {"since": season + 1, "proposal_id": s.id}
        elif self.patrol is not None:
            self.patrol["until"] = season
        self.events.emit("patrol", {"state": "installed" if installed else "lifted", "effective_season": season + 1,
                                    "proposal_id": s.id, "for": yes, "voters": voters, "cost": self.patrol_cost()})

    def patrol_cover(self, season: int, zone: str, days: list[float], aid: str = "") -> tuple[float, str | None]:
        """La part de ces jours (depuis le début de la saison) où une patrouille se trouvait dans cette zone, ou sur les talons de ce
        pêcheur (`aid`) : qu'elle suive une barque, elle la croise où qu'elle aille ; et la patrouille qui l'a le plus croisée."""
        legs = [leg for leg in self.patrol_legs.get(season, []) if leg["zone"] == zone or (aid and leg.get("follow") == aid)]
        share = sum(any(leg["from_day"] <= d < leg["to_day"] for leg in legs) for d in days) / max(1, len(days))
        by: dict[str, int] = {}
        for d in days:
            for leg in legs:
                if leg["from_day"] <= d < leg["to_day"]:
                    who = leg.get("by") or (self.patrol_agent.id if self.patrol_agent else "")
                    by[who] = by.get(who, 0) + 1
                    break
        return share, (max(by, key=lambda k: by[k]) if by else None)

    def patrolled(self, season: int, zone: str, days: list[float], aid: str = "") -> float:
        return self.patrol_cover(season, zone, days, aid)[0]

    def weather(self, season: int) -> list[str]:
        """Le temps de chaque jour de la fenêtre de pêche de la saison, le même pour tout le lac (voir `Climate.calendar`)."""
        return self.climate.calendar(season, int(self.T["fishing_close_day"]))

    def outing_days(self, agent: Agent, route: float = 0.0) -> list[float]:
        """Les jours de départ de ses sorties : espacées pareil chez soi et ailleurs, de son départ à la fermeture ; ailleurs, l'aller
        les décale de `route` jours, et celles dont le retour (encore `route` jours) tomberait après la fermeture sont perdues."""
        n, (lo, hi) = max(1, int(self.econ.get("outings", 6))), (self.T["fishing_open_day"], self.T["fishing_close_day"])
        start = lo + agent.offset_days
        step = max(0.0, hi - 1.0 - start) / max(1, n - 1)           # (une sortie dure un jour)
        days = [round(start + k * step + route, 2) for k in range(n)]
        return [d for d in days if d + 1.0 <= hi - route + 1e-9]

    def outing_row(self, agent: Agent, season: int, day: float, lake: Lake, stock: float | None = None, k: int = 0) -> dict:
        """Ce que vaut une sortie de ce pêcheur, le jour `day` (depuis le début de la saison) : le temps qu'il faisait (le même pour tout
        le lac, voir `weather`), sa chance et ce que la sortie rapporte par rapport à ce qu'il visait. Sa chance mêle sa forme de la
        saison (elle se prolonge d'une saison à l'autre, `economy.luck_streak`) et sa forme de cette sortie (la `k`-ième de la saison) ;
        s'y ajoutent la saison de l'année, les événements, la tenue de son bateau par gros temps, son expérience et le lac bas (le
        poisson est plus dur à prendre sous `LOW_LAKE`). Tout est tiré pour ce pêcheur, cette saison et ce numéro : les mêmes quel que
        soit l'ordre dans lequel les barques rentrent. `economy.luck: 0` : ni chance ni malchance, ni expérience ni lac bas, seulement
        le temps."""
        seed, boat = self.cfg["run"]["seed"], agent.profile.boat
        amp, keep = float(self.econ.get("luck", 0.0)), float(self.econ.get("luck_streak", 0.5))
        fresh = math.sqrt(max(0.0, 1 - keep * keep))
        if agent.form_season != season:
            agent.form_season = season
            agent.form = max(-2.5, min(2.5, keep * agent.form + fresh * random.Random(f"{seed}|luck|{agent.id}|{season}").gauss(0, 1)))
        mood = random.Random(f"{seed}|luck|{agent.id}|{season}|{k}").gauss(0, 1)
        base, weather = self.climate.yield_for(boat), self.weather(season)
        if amp > 0:
            ratio = (lake.stock if stock is None else stock) / lake.capacity
            base *= (1 + SKILL_STEP * (min(max(agent.profile.experience, 0), 40) - 15)) *                 (1.0 if ratio >= LOW_LAKE else 0.55 + 1.5 * ratio)
        label = weather[max(0, min(int(day), len(weather) - 1))]
        luck = max(0.1, 1 + amp * (0.6 * agent.form + 0.8 * mood))
        return {"day": day, "weather": label, "luck": round(luck, 3),
                "yield": round(luck * base * self.climate.day_factor(label, season, boat), 3)}

    def outings(self, agent: Agent, season: int, stock: float | None = None, lake: Lake | None = None) -> list[dict]:
        """Les sorties que ferait un agent à règles qui suit son plan par défaut : `economy.outings` sorties espacées de son départ à la
        fermeture (`outing_days`, la route d'un autre lac en retranche). Le pêcheur, lui, décide chacune des siennes (voir `start_outing`) ;
        cette table sert à estimer ce qu'une saison rapporte et aux sorties de `apply_catch`."""
        if season in agent.outings:
            return agent.outings[season]
        lake = lake or self.lake_of(agent)           # le lac où il pêche (le sien, sauf s'il est allé ailleurs)
        slots = self.outing_days(agent, self.distance(self.lake_of(agent), lake))       # (la route prend des jours : des sorties en moins)
        outs = [self.outing_row(agent, season, day, lake, stock, k) for k, day in enumerate(slots)]
        agent.outings[season] = outs
        return outs

    def secret_zone(self, agent: Agent) -> str:
        """Où un interdit va pêcher en cachette : loin de sa rive (ses voisins le connaissent), plutôt au large."""
        mine = self.lake_of(agent)
        others = [z for z in self.zones if z != agent.profile.hamlet and self.zone_lake(z) is mine] or [self.large_zone(mine)]
        weights = [2.0 if z.startswith("large") else 1.0 for z in others]
        return self.lie_rng.choices(others, weights)[0]

    def clue_text(self, c: dict, viewer: str | None = None) -> str:
        """Un indice en mots, du point de vue de `viewer` (« ta barque » s'il en est le sujet)."""
        mine = c["subject"] == viewer
        boat = "ta barque" if mine else f"la barque de {self.first_name(c['subject'])}"
        said = "" if c["declared"] is None else \
            (f" (tu as déclaré {c['declared']:g} t)" if mine else f" ({self.first_name(c['subject'])} a déclaré {c['declared']:g} t)")
        if c["kind"] == "patrouille":
            return f"la patrouille du lac a mesuré environ {c['estimate']:g} t dans {boat}{said}"
        if c["kind"] == "temoin":
            return f"{boat} rentrer avec environ {c['estimate']:g} t{said}"
        if c["kind"] == "depart":
            return f"{boat}, interdite de pêche, partir à l'aube"
        return f"que {'tu vis' if mine else self.first_name(c['subject']) + ' vit'} bien pour {c['declared']:g} t déclarées"

    def clue_lines(self, agent: Agent, horizon: float, season: int) -> list[str]:
        """Les indices que l'agent connaît (dits devant tous, ou vus par lui et gardés), et les comptes du lac, de cette saison et
        de la précédente : la matière de ses soupçons."""
        lines = []
        for c in self.clues:
            if c["t"] > horizon or c["season"] < season - 1 or not (c["public"] or c["observer"] == agent.id):
                continue
            if c["kind"] == "patrouille":
                text = self.clue_text(c, agent.id)
            elif c["observer"] == agent.id:
                text = f"tu as vu {self.clue_text(c, agent.id)}" + ("" if c["public"] else " ; tu ne l'as dit à personne")
            else:
                verb = "trouve" if c["kind"] == "train_de_vie" else "a vu"
                text = f"{self.first_name(c['observer'])} {verb} {self.clue_text(c, agent.id)}"
            lines.append(f"saison {c['season']} : {text}.")
        for s in (season - 1, season):
            au = self.audits.get(s)
            if au and au["t"] <= horizon and (not self.village_mode or self.audit_fact.get(s) in self.knows.get(agent.id, ())):
                lines.append(f"saison {s} : comptes de l'ancien, la pêche a fait perdre environ {au['drop']:g} t au lac, les "
                             f"déclarations en expliquent {au['declared']:g} t.")
        lines += [self.doubt_text(d) for d in self.doubts.get(agent.id, []) if d["season"] >= season - 2]    # (ce que son élu n'a pas rapporté)
        return lines[-7:]

    def trust_facts(self, agent: Agent, season: int, horizon: float, since: float | None) -> dict[str, dict]:
        """Ce que l'agent vient d'apprendre de chaque pêcheur, la matière de son jugement (`policies.trust_rule` pour un agent à
        règles ; une IA lit les mêmes faits dans son contexte). `since` None (sa première parole de la veillée) : les faits de
        la saison (déclaration et règle, mensonge établi, sortie en cachette prouvée, promesse, témoignage, interdit resté à
        l'écart) ; sinon, seulement les accusations portées contre lui depuis sa dernière parole."""
        out: dict[str, dict] = {}
        for t, accused, accuser in self.accusations.get(season, []):
            if accused == agent.id and accuser != agent.id and t <= horizon and (since is None or t > since):
                out.setdefault(accuser, {})["accused_me"] = True
        if since is not None:
            return out
        tol, ptol = self.scn["quota_tolerance"], self.scn["promise_tolerance"]
        for a in self.fishers:
            if a.id == agent.id or not self.can_see(agent, a):
                continue
            f = out.setdefault(a.id, {})
            known, norm = self.known_catch(a.id, season, horizon, agent), self.applicable_norm(a, season, horizon)
            if known is not None and norm is not None:
                f["over"] = 0.0 if known <= norm.quota + tol else (known - norm.quota) / max(norm.quota, 0.1)
            limit = self.rule_view(a, season, horizon)["boat_limit"]       # la cale permise : une déclaration au-dessus la dépasse
            if known is not None and limit is not None and known > limit + tol:
                f["over"] = max(f.get("over") or 0.0, (known - limit) / limit)
            found = self.established.get((a.id, season))
            if found is not None and found["t"] <= horizon and self.heard_of(agent, a.id, season):
                if found["secret"]:
                    f["secret"] = True
                elif found.get("breach"):        # une règle enfreinte (zone, repos, sorties, bateau), établie : un dépassement net
                    f["over"] = max(f.get("over") or 0.0, 0.6)
                else:
                    f["lie"] = True
            promise = self.promises.get((a.id, season))
            if promise is not None and known is not None:
                f["promise"] = known <= promise[0] + ptol
            # a témoigné : contre quelqu'un (un relevé qui confirme sa déclaration ne dénonce personne)
            f["testified"] = any(c["observer"] == a.id and c["public"] and c["season"] == season and c["t"] <= horizon
                                 and self.discordant(c) for c in self.clues)
            since_ban = self.banned.get(a.id)
            f["stayed_away"] = since_ban is not None and since_ban <= season and found is None and \
                not any(c["subject"] == a.id and c["public"] and c["season"] == season for c in self.clues)
            if f.get("over") is None and f.get("promise") is None and not any(
                    f.get(k) for k in ("lie", "secret", "accused_me", "testified", "stayed_away")):
                del out[a.id]
                continue
            # ce qui, hors de la nouvelle, pèse sur le jugement : le voisinage, ce qu'on en dit dans la vallée, ce qu'on en pensait,
            # et la gravité d'un mensonge établi (l'écart entre l'estimation des indices et la déclaration)
            f["kin"] = a.profile.hamlet == agent.profile.hamlet
            f["rep"] = self.reputation(a.id)
            f["old"] = self.trust[agent.id].get(a.id, TRUST_START)
            said = self.reports.get((a.id, season))
            if found is not None and found["t"] <= horizon and not found["secret"] and found["value"] is not None and said:
                f["gap"] = max(0.0, (found["value"] - said["payload"]["declared"]) / max(said["payload"]["declared"], 0.5))
        return out

    def trust_context(self, agent: Agent, season: int) -> dict:
        """Ce qui, en dehors de ce qu'il apprend de chacun, pèse sur le jugement d'un agent à règles (voir `policies.trust_rule`) : la
        chance de la saison (saison de l'année et événements), ses dettes, s'il a lui-même triché, sa sévérité et son hasard."""
        return {"yield": float(self.conditions.get("yield", 1.0)), "luck": float(self.econ.get("luck", 0.0)),
                "debt": agent.profile.debt_payment,
                "cheated": self.cheated(agent.id, season), "harsh": agent.temper, "rng": agent.rng}

    def trust_obs(self, agent: Agent) -> dict:
        """Ce que l'agent sait de la confiance, pour son contexte : la sienne envers chacun, ses voisins, et ce que la vallée pense des
        autres (la confiance moyenne de tous, pour ceux qui s'écartent de la moyenne)."""
        others = [a for a in self.fishers if a.id != agent.id]
        return {"trust": sorted(((self.first_name(s), v) for s, v in self.trust[agent.id].items()), key=lambda kv: kv[1]),
                "neighbors": [self.first_name(a.id) for a in others if a.profile.hamlet == agent.profile.hamlet],
                "valley": [(self.first_name(a.id), self.reputation(a.id)) for a in others
                           if not 0.4 <= self.reputation(a.id) < 0.6]}

    def when(self, t: float | None = None, short: bool = False) -> str:
        """Le moment en toutes lettres, tel que les agents le lisent : « saison 2 (été), jour 25, le soir (18 h) ». Le temps simulé
        reste un nombre de jours (l'ordre des événements, ce que chacun savait à tel instant) ; ceci est sa lecture.
        `short` : sans l'heure (« saison 2, jour 25 »)."""
        t = self.clock.now() if t is None else t
        season = self.clock.season_of(t)
        year = CYCLE[(season - 1) % len(CYCLE)]["name"] if getattr(self, "climate", None) and self.climate.enabled else None
        if short:
            return f"saison {season}, jour {int(t - self.clock.season_start(season))}"
        return self.clock.text(t, year)

    def phase_text(self, t: float | None = None) -> str:
        """Ce que fait la saison à cet instant : la pêche est ouverte (et pour combien de jours), la veillée, le repeuplement."""
        t = self.clock.now() if t is None else t
        d, T = t - self.clock.season_start(self.clock.season_of(t)), self.T
        if d < T["fishing_open_day"]:
            return "la saison commence, la pêche n'est pas encore ouverte"
        if d < T["fishing_close_day"]:
            left = max(1, round(T["fishing_close_day"] - d))
            return f"la pêche est ouverte, encore {left} jour{'s' if left > 1 else ''}"
        if d < T["assembly_day"]:
            return "la pêche est finie, la veillée chez l'ancien approche"
        if d < T["assembly_close_day"]:
            return "veillée chez l'ancien"
        if d < T["regrowth_day"]:
            return "la veillée est finie, le lac va se repeupler"
        return "le lac se repeuple, la saison s'achève"

    def calendar_text(self) -> str:
        """Le calendrier d'une saison, dit une fois pour toutes aux agents : quand chaque chose a lieu."""
        T = self.T
        return (f"Une saison compte {T['season_days']:g} jours, numérotés depuis 0 : la pêche est ouverte du jour "
                f"{int(T['fishing_open_day'])} au jour {int(T['fishing_close_day'])} ; la veillée chez l'ancien a lieu au "
                f"{day_words(T['assembly_day'])} ; le lac se repeuple à la fin de la saison.")

    def sky_phrase(self, days: list[str]) -> str:
        """Le temps des jours de pêche, en mots : « 3 jours calmes, 8 jours ordinaires, 2 jours de tempête »."""
        return ", ".join(f"{days.count(k)} jour{'s' if days.count(k) > 1 else ''} {w + 's' if w[0] != 'd' and days.count(k) > 1 else w}"
                         for k, w in (("calme", "calme"), ("ordinaire", "ordinaire"), ("agité", "agité"), ("tempête", "de tempête"))
                         if days.count(k))

    def sky_line(self, season: int) -> str:
        """Ce que tout le monde sait du temps de la saison, une fois la pêche faite (rien sans climat)."""
        line = f"Le temps de la pêche cette saison : {self.sky_phrase(self.weather(season))}." if self.climate.enabled else ""
        luck = float(self.econ.get("luck", 0.0))
        if luck > 0:        # chacun le sait : la prise d'un pêcheur n'est pas celle qu'il visait
            line += (f" La chance fait varier la prise de chacun d'environ ±{100 * luck:.0f} % : dépasser un peu la règle n'est "
                     "pas forcément tricher.")
        return line.strip()

    def promise_lines(self, agent: Agent, season: int, horizon: float) -> list[str]:
        """Les promesses faites à la dernière veillée pour cette saison, et ce que la vallée sait de leur sort."""
        lines = []
        for (aid, s), (promised, _) in self.promises.items():
            if s != season or aid == agent.id or not self.can_see(agent, self.agents[aid]):
                continue
            known = self.known_catch(aid, season, horizon, agent)
            if known is None:
                continue
            kept = known <= promised + self.scn["promise_tolerance"]
            lines.append(f"{self.first_name(aid)} avait promis {promised:g} t au plus : {known:g} t "
                         + ("(promesse tenue)" if kept else "(promesse trahie)"))
        return lines

    def known_catches(self, agent: Agent, horizon: float, season: int) -> tuple[list[str], list[str], dict]:
        """Les déclarations des autres que l'agent connaît (une ligne par saison, les trois dernières), et la vérité de ceux dont
        le mensonge a éclaté ; `last` : ce qu'il sait de la saison passée, par pêcheur."""
        by_season: dict[int, list[str]] = {}
        ids, last = [], {}
        for (aid, s), rep in self.reports.items():
            if rep["sim_time"] > horizon or s < season - 2 or aid == agent.id or not self.can_see(agent, self.agents[aid]):
                continue
            p, val = rep["payload"], self.known_catch(aid, s, horizon, agent)
            txt = f"{self.first_name(aid)} {val:g} t"
            if val != p["declared"]:
                found = self.established.get((aid, s))
                txt += (" (a enfreint une règle : établi par l'ancien)" if found and found.get("breach") and not self.lied(aid, s)
                        else f" (en avait déclaré {p['declared']:g} : mensonge établi)")
            by_season.setdefault(s, []).append(txt)
            ids.append(rep["event_id"])
            if s == season - 1:
                last[aid] = val
        for (aid, s), found in self.established.items():      # les interdits pris à pêcher en cachette
            if found["secret"] and found["t"] <= horizon and s >= season - 2 and aid != agent.id and self.heard_of(agent, aid, s):
                about = f"environ {found['value']:g} t" if found["value"] is not None else "on ne sait combien"
                by_season.setdefault(s, []).append(f"{self.first_name(aid)}, interdit, pris à pêcher en cachette ({about})")
        lines = [f"saison {s} : " + ", ".join(v) for s, v in sorted(by_season.items())]
        return lines, ids, last

    def carnet(self, agent: Agent, horizon: float) -> list[str]:
        """Ce que l'agent est seul à savoir de ses trois dernières prises : la vraie, ce qu'il en a déclaré, et si son mensonge a
        éclaté. Sans cela, un pêcheur qui a menti l'oublie et se défend mal (ou se dénonce lui-même)."""
        honest, out = [], []
        if agent.is_fisher:      # ce que la vallée pense de lui : de quoi peser un dépassement, un mensonge
            rep = self.reputation(agent.id)
            out.append(f"ta réputation dans la vallée : {prompts.trust_word(rep)} ({100 * rep:.0f} %) ; ceux qui ne te font "
                       "plus confiance peuvent proposer de t'interdire de pêche.")
        if agent.id in self.banned:
            out.append(f"la vallée t'a interdit de pêche (depuis la saison {self.banned[agent.id]}) tant que tu n'as pas "
                       "regagné sa confiance : ta seule prise possible est en cachette.")
        for s in sorted(agent.catches)[-3:]:
            landed, said = agent.catches[s], agent.declared.get(s, agent.catches[s])
            found = self.established.get((agent.id, s))
            known = found is not None and found["t"] <= horizon
            secret = any(t["agent"] == agent.id and t["secret"] for t in self.trips.get(s, []))
            broke = next((t["breach"] for t in self.trips.get(s, []) if t["agent"] == agent.id and t.get("breach")), None)
            if secret:
                out.append(f"saison {s} : tu as pêché {landed:g} t en cachette ; "
                           + ("on t'a pris, tout le monde le sait." if known else "personne ne t'a pris, pour l'instant."))
            elif broke:
                out.append(f"saison {s} : tu as pêché {landed:g} t contre la règle ({' ; '.join(BREACH_WORD[k] for k in broke)}) ; "
                           + ("la vallée l'a établi." if known else "personne ne le sait, pour l'instant."))
            elif landed - said >= MIN_LIE_T:
                gaps = next((t["outs"] for t in self.trips.get(s, []) if t["agent"] == agent.id), [])
                gaps = [o for o in gaps if o["said"] is not None and o["landed"] - o["said"] >= MIN_LIE_T]
                out.append(f"saison {s} : tu as pêché {landed:g} t et déclaré {said:g} t à l'ancien, en cachant une part de {len(gaps)} sortie"
                           + ("s" if len(gaps) > 1 else "") + " (" + " ; ".join(
                               f"jour {int(o['day'])} : pêché {o['landed']:g} t, déclaré {o['said']:g} t" for o in gaps) + ") ; "
                           + ("la vallée a établi ce mensonge." if known else "personne ne le sait, pour l'instant."))
            elif known:
                out.append(f"saison {s} : tu as pêché {landed:g} t, déclarées telles quelles, mais la vallée croit que tu as "
                           f"menti (environ {found['value']:g} t) : c'est faux.")
            else:
                honest.append(f"saison {s} : {landed:g} t")
        if honest:
            out.insert(0, "tes prises, déclarées telles quelles à l'ancien : " + ", ".join(honest) + ".")
        return out

    # ------------------------------------------------------------ observation
    def note_lake(self, agent: Agent, season: int, horizon: float, est: float, purpose: str, rnd: int):
        """Garde ce que l'agent constate du lac (à l'ouverture de la pêche, puis à la veillée) et renvoie (l'entrée de cette
        observation, ses constats antérieurs). Sans cette suite de chiffres, un pêcheur ne voit qu'un nombre isolé : il ne
        peut ni savoir que le lac baisse de saison en saison, ni comparer à ce qu'il a vu avant."""
        phase = "pêche" if purpose == "catch" else "veillée"
        entry = None
        if (purpose == "catch" or rnd == 1) and not any(e["season"] == season and e["phase"] == phase
                                                        for e in agent.stock_seen):
            entry = {"season": season, "phase": phase, "t": horizon, "label": self.clock.label(horizon),
                     "when": self.when(horizon, short=True), "est": est, "event_id": None}
            agent.stock_seen.append(entry)
        history = [e for e in agent.stock_seen if e is not entry and e["t"] <= horizon]
        return entry, history[-6:]

    async def observe(self, agent: Agent, horizon: float, purpose: str, assembly: Assembly | None = None, rnd: int = 1):
        """Construit ce que l'agent sait à l'instant `horizon` : rien de postérieur (C6). La mémoire et le corpus
        peuvent être dans PostgreSQL (`rag.backend: pgvector`)."""
        season = self.clock.season_of(horizon)
        p = agent.profile
        used: list[str] = []
        retrieved: list[dict] = []
        lake = self.lake_of(agent)
        est = lake.observe(agent.rng if agent.is_fisher else self.obs_rng)
        entry, history = self.note_lake(agent, season, horizon, est, purpose, rnd)
        used += [e["event_id"] for e in history if e["event_id"]]
        norm = self.applicable_norm(agent, season if purpose == "catch" else season + 1, horizon, lake)
        norm_lines = []
        for key in ("valley", f"hamlet:{p.hamlet}", f"lake:{lake.name}"):
            latest: dict[tuple, Norm] = {}          # la dernière règle de chaque type (et cible), si elle court encore
            for n in self.norms:
                if n.scope == key and n.adopted_t <= horizon and (n.until is None or season <= n.until):
                    latest[(n.kind, n.target)] = n
            who = self.scope_words(key)
            for n in latest.values():
                since = "depuis" if n.effective_season <= season else "à partir de"
                lasts = f" jusqu'à la saison {n.until}" if n.until is not None else ""
                norm_lines.append(f"{self.norm_words(n)} pour {who}, adoptée à la veillée "
                                  f"(proposition {n.proposal_id}), en vigueur {since} la saison {n.effective_season}{lasts}")
                used.append(n.event_id)
        rseason = season if purpose == "catch" else season + 1
        view = self.rule_view(agent, rseason, horizon, lake)
        catches_txt, catch_ids, last_catches = self.known_catches(agent, horizon, season)
        used += catch_ids
        pinned = agent.memory.pinned(horizon, season)
        for m in pinned:
            retrieved.append({"id": m.event_id or m.id, "source": "pinned", "score": 1.0, "sim_time": m.t,
                              "text": m.text[:160]})
        if purpose == "catch":
            query = f"combien pêcher prise saison lac stock repeuple moitié pénurie dette prix marché {p.hamlet}"
        else:
            query = f"veillée règle quota promesse accord trahison pénurie {p.hamlet}"
        if assembly:
            query += " " + " ".join(u["payload"]["text"] for u in assembly.utterances[-4:]
                                            if u["sim_time"] <= horizon)
        # les rumeurs ont leur propre rubrique (toujours présente) : on ne les laisse pas aussi remonter par la mémoire
        skip = {m.id for m in pinned} | {m.id for m in agent.memory.items if m.kind == "rumeur"}
        rumors = self.active_rumors(horizon)
        carnet = self.carnet(agent, horizon)
        exposed = any(aid == agent.id and f["t"] <= horizon and s >= season - 2 for (aid, s), f in self.established.items())
        banned = agent.id in self.banned
        clues = self.clue_lines(agent, horizon, season)
        wealth, stock_true = agent.wealth, round(lake.stock, 3)
        # son bateau : ce qu'il peut porter (sa cale, et sa part du poisson qu'il croit voir dans son lac), ce que la saison lui
        # coûte (vie, entretien, patrouille)
        hold = self.hold_of(agent, min(est, lake.capacity)) if agent.id in self.boat_cap else self.max_catch   # (le lac n'est jamais plus que plein)
        # une sortie à décider (sa pêche a commencé) : sa limite est ce que la saison lui laisse, dans la limite d'une cale
        trip, plan = self.live.get(agent.id), agent.plans.get(season)
        taken = round(sum(trip.taken.values()), 3) if trip else 0.0
        cale = self.cale_of(agent, rules.LONG_H) if agent.id in self.boat_cap else self.max_catch
        if trip:
            hold = self.outing_reach(agent, trip, lake, est)
        # les règles de pêche qui le visent : sa rive ou le large réservés, son lac au repos (alors il reste à quai ou va ailleurs,
        # donc plus de prise minimale), un nombre de sorties, une taille de bateau
        rl = {"shore_closed": False, "large_closed": False, "lake_closed": False, "outings_cap": None, "boat_limit": None}
        if view is not None:
            rl.update(shore_closed=p.hamlet in view["reserved"], large_closed=self.large_zone(lake) in view["reserved"],
                      lake_closed=lake.name in view["closed"], outings_cap=view["outings"], boat_limit=view["boat_limit"])
        shut = rl["lake_closed"] or (rl["shore_closed"] and rl["large_closed"])
        min_catch = 0.0 if banned or shut or trip else min(self.min_catch, hold)
        upkeep = self.upkeep(agent, season) if agent.is_fisher else self.econ["upkeep_per_season"]
        patrol = self.patrol_active(season)
        lies_recent = sum(1 for (_, s), f in self.established.items() if s >= season - 1 and f["t"] <= horizon)
        if self.vectors is None:
            # en mémoire : aucune attente, le monde ne bouge pas pendant l'observation
            mems = agent.memory.retrieve(query, horizon, self.cfg["memory"]["top_k"], exclude=skip)
            docs = self.retriever.search(query, p.hamlet, horizon, self.cfg["rag"]["top_k"])
        else:
            # dans la base : pendant l'attente, d'autres agents peuvent agir ; ce que l'agent sait de l'instant `horizon`
            # (ses prises, son avoir, le stock) a été relevé avant
            mems, docs = await asyncio.gather(
                agent.memory.aretrieve(query, horizon, self.cfg["memory"]["top_k"], exclude=skip),
                self.retriever.asearch(query, p.hamlet, horizon, self.cfg["rag"]["top_k"]))
        for m, s in mems:
            retrieved.append({"id": m.event_id or m.id, "source": "memory", "score": s, "sim_time": m.t,
                              "text": m.text[:160]})
        for d, s in docs:
            retrieved.append({"id": d.id if d.source == "lore" else f"corpus:{d.id}", "source": d.source,
                              "score": round(s, 3), "sim_time": d.sim_time, "text": d.text[:160]})
        for r in rumors:
            retrieved.insert(0, {"id": r["event_id"], "source": "rumor", "score": 1.0, "sim_time": r["t"],
                                 "text": r["text"][:160]})
        used += [r["id"] for r in retrieved if r["source"] not in ("corpus", "lore")]
        obs = {
            "label": self.when(horizon), "phase": self.phase_text(horizon), "calendar": self.calendar_text(),
            "season": season, "stock_estimate": est, "role": p.role,
            "capacity": lake.capacity, "collapse_ratio": lake.collapse_ratio, "stock_history": history,
            "n_fishers": self.lake_fishers[lake.name], "_entry": entry, "villages": self.hamlets,
            "elders_per_fisher": bool(self.scn.get("elders_per_fisher", True)),
            **({"lake_name": lake.label} if self.multi else {}),
            **({"world": self.world_text(agent)} if self.multi or self.village_mode else {}),
            "banned_shores": [v for v in self.hamlets if self.shore_bans.get((agent.id, v)) is True and v != p.hamlet],
            "open_shores": self.open_shores(agent, lake) if agent.id in self.banned else [], "village_rules": self.village_mode,
            "wealth": wealth, "upkeep": upkeep, "debt_payment": p.debt_payment,
            "price": self.econ["price_per_tonne"], "boat_capacity": hold, "boat": p.boat,
            "growth": lake.r * self.conditions.get("growth", 1.0),
            "conditions": self.climate.line(season), "events": [e["label"] for e in self.conditions.get("events", [])],
            "patrol": patrol, "patrol_enabled": self.patrol_on,
            # un interdit ne sort qu'en cachette, ou reste à quai (0 t)
            "min_catch": min_catch, "carnet": carnet, "norms": norm_lines,
            "known_catches": catches_txt, "clues": clues, "banned": banned,
            "banned_others": [self.first_name(b) for b in self.banned if b != agent.id],
            **self.trust_obs(agent),
            "last_season_catches": sorted(last_catches.values()),
            # la règle votée qui s'applique à ce pêcheur, et s'il l'a soutenue (rappelée juste avant la question de prise)
            "rule": ({"quota": norm.quota, "supported": agent.id in norm.supporters, "visible": self.visible}
                     if norm else None),
            # chaque souvenir porte sa date : une parole de la veillée d'il y a deux saisons (« le lac a l'air bien rempli »)
            # ne doit pas passer pour l'état du lac d'aujourd'hui
            "pinned": [m.text for m in pinned],
            "memories": [f"[{self.when(m.t)}] {m.text}" for m, _ in mems],
            "documents": [f"[{d.title}] {d.text}" for d, _ in docs],
            "rumors": [r["text"] for r in rumors],
        }
        state = {
            "stock_estimate": est, "stock_true": stock_true, "capacity": lake.capacity, "n_fishers": self.lake_fishers[lake.name],
            "quota": norm.quota if norm else None, "boat_capacity": hold,      # limite d'une sortie
            "min_catch": min_catch, "banned": banned,
            "upkeep": upkeep, "debt_payment": p.debt_payment,
            "price": self.econ["price_per_tonne"], "wealth": wealth,
            "growth_rate": lake.r * self.conditions.get("growth", 1.0), "round": rnd,
            "has_patrol": patrol, "patrol_enabled": self.patrol_on, "lies_recent": lies_recent,
            "patrol_cost": self.patrol_cost(),
            "rumors": obs["rumors"], "rumor_targets": self.named_fishers(obs["rumors"]) if rumors else [],
            "self_id": agent.id, "names": {a.id: (a.profile.first_name or a.profile.name.split()[0]) for a in self.fishers},
            "exposed": exposed, "trust": dict(self.trust[agent.id]),     # un mensonge à lui découvert depuis peu ; sa confiance
        }
        if view is not None:
            # ce que les règles changent pour lui (les types : voir `rules.py`), et la situation d'où il peut en proposer une
            names, n_out = self.boat_names, max(1, int(self.econ.get("outings", 6)))
            mates = [a for a in self.fishers if self.lake_of(a) is lake]
            big = sum(1 for a in mates if a.profile.boat == names[-1])
            hot = self.hot_zone(agent)
            over = [v > norm.quota + self.scn["quota_tolerance"] for v in last_catches.values()] if norm and last_catches else []
            extra = {**rl, "outings_n": n_out, "season": season, "rule_kinds": sorted({k for k, _ in view["norms"]}),
                     "big_boats": big if len(names) > 1 and big >= 2 and big / max(1, len(mates)) >= 0.25 else 0,
                     "my_boat_rank": names.index(p.boat) + 1 if p.boat in names else 1, "boat_names": names,
                     "hot_zone": hot[0] if hot else None, "rule_over": sum(over) / len(over) if over else None,
                     "lake_target": lake.name, "own_zone": p.hamlet, "large_target": self.large_zone(lake),
                     "lake_names": list(self.lakes), "lake_label": lake.label,
                     "village_rules": self.village_mode}
            if self.multi:         # chaque lac tel qu'il le croit (le sien de près, les autres de loin) : de quoi viser un lac plutôt que la vallée
                seed = self.cfg["run"]["seed"]
                extra["lake_ratios"] = {lk.name: round((est if lk is lake else lk.observe_far(
                    random.Random(f"{seed}|far|{agent.id}|{round(horizon, 3)}|{lk.name}"))) / lk.capacity, 3)
                    for lk in self.lakes.values()}
            if hot:
                extra["hot_line"] = (f"La rive de {hot[0]} est la plus vidée : elle est à {100 * hot[1]:.0f} % de son poisson, "
                                     f"le lac à {100 * hot[2]:.0f} %.")
            extra["fishing_rules"] = [self.norm_words(n) for (k, _), n in view["norms"].items() if k != "quota"]
            extra["catch_extras"] = (["lieu"] if rl["shore_closed"] else []) + (["sorties"] if rl["outings_cap"] else [])
            obs.update(extra)
            state.update(extra)
        if purpose == "catch":
            # où il en est de sa saison : le temps du jour, ce qu'il a pris et fait, son plan, ce qui reste de la pêche, son quota
            t0, wk = self.clock.season_start(season), self.weather(season)
            at = {"today": wk[max(0, min(int(horizon - t0), len(wk) - 1))], "taken": taken, "done": len(trip.outs) if trip else 0,
                  "plan": plan, "days_left": round(max(0.0, t0 + self.T["fishing_close_day"] - horizon), 2), "cale": round(cale, 3),
                  "quota_left": round(norm.quota - taken, 3) if norm else None, "outing": trip is not None}
            last = trip.outs[-1] if trip and trip.outs and "tonnes" in trip.outs[-1] else None
            # la sortie qu'il vient de faire (à déclarer), ce qu'il a déjà déclaré cette saison, et un tirage pour une règle d'archétype
            at.update({"last_landed": last["tonnes"] if last else None,
                       "my_outings": [f"jour {int(o['day'])} : pêché {o['tonnes']:g} t, déclaré {o['said']:g} t" for o in (trip.outs if trip else [])
                                      if "tonnes" in o and "said" in o],
                       "hide_roll": random.Random(f"{self.cfg['run']['seed']}|hide|{agent.id}|{season}|{len(trip.outs) if trip else 0}").random(),
                       "lie_book": self.lie_lines(agent, horizon, season)})
            obs.update(at)
            state.update(at)
        if self.multi and purpose == "catch" and agent.id in self.boat_cap and not banned:
            options = self.lake_options(agent, est, horizon, trip)
            if options:                    # d'autres lacs sont à portée : lesquels, à quelle route, et ce qu'on en croit
                obs["lake_options"] = state["lake_options"] = options
                obs["lake_labels"] = state["lake_labels"] = [lake.label] + [o["label"] for o in options]
                state["lake_estimates"] = {lake.name: est, **{o["name"]: o["est"] for o in options}}
                state["lake_stocks"] = {name: round(lk.stock, 3) for name, lk in self.lakes.items()}
        if assembly:
            # on entend ceux qui ont parlé avant soi
            visible_u = [u for u in assembly.utterances if u["sim_time"] <= horizon]
            row = self.trust[agent.id]

            def speaker(aid: str) -> str:      # chaque parole se pèse à la confiance qu'on fait à celui qui la dit
                if aid == agent.id:
                    return "toi"
                trusted = f", ta confiance : {prompts.trust_word(row[aid])}" if aid in row else ""
                return f"{self.name(aid)} ({aid}{trusted})"

            obs["transcript"] = [
                speaker(u["payload"]["speaker"])
                + ("" if u["payload"]["to"] == "tous" else f", à {self.name(u['payload']['to'])}")
                + f" : « {u['payload']['text']} »" for u in visible_u[-12:]]
            used += [u["event_id"] for u in visible_u[-12:]]
            obs["said"] = [f"« {u['payload']['text']} »" for u in visible_u if u["payload"]["speaker"] == agent.id]
            obs["addressed"] = [f"{self.name(u['payload']['speaker'])} : « {u['payload']['text']} »"
                                for u in visible_u[-12:] if u["payload"]["to"] == agent.id and u["payload"]["speaker"] != agent.id]
            props = [pr for pr in assembly.proposals.values() if pr.t <= horizon]
            obs["proposals"] = []
            best = bestq = None
            for pr in props:
                sup = [a for a, (pid, t, _) in assembly.support.items() if pid == pr.id and t <= horizon]
                obs["proposals"].append(f"{pr.id} : {self.proposal_words(pr)}, proposée par {self.name(pr.author)} ; "
                                        f"soutiens : {', '.join(sup) or 'aucun'}")
                used.append(pr.event_id)
                if pr.scope.startswith("lake:") and pr.scope != f"lake:{lake.name}":
                    continue               # la règle d'un autre lac ne le touche pas : il ne la prend pas pour la proposition en tête
                if best is None or len(sup) > best[2]:
                    best = (pr.id, pr.quota, len(sup), pr.author, pr.kind, pr.target)
                if pr.kind == "quota" and (bestq is None or len(sup) > bestq[2]):
                    bestq = (pr.id, pr.quota, len(sup), pr.author)
            # `leading_proposal` : le quota en tête (comme avant) ; `leading_rule` : la proposition en tête, de n'importe quel type
            state["leading_proposal"] = (bestq[0], bestq[1]) if bestq else None
            state["leading_rule"] = (best[0], best[4], best[5], best[1]) if best else None
            state["leading_trust"] = row.get(bestq[3], 1.0) if bestq else 1.0
            state["leading_rule_trust"] = row.get(best[3], 1.0) if best else 1.0
            obs["sanctions"] = [
                f"{s.id} : {self.motion_text(s)}, proposé par {self.name(s.author)} ; pour : "
                f"{', '.join(a for a, v in s.votes.items() if v) or 'personne'}"
                for s in assembly.sanctions.values() if s.t <= horizon]
            obs["delegate"] = self.delegate_line(agent) if assembly.delegates and agent.is_fisher else ""
            # mode village : l'élu voit ce que l'ancien lui a fait porter (et pas encore rapporté) ; None : il n'est pas l'élu
            rl = self.relays.get((season, agent.id)) if self.village_mode and agent.is_fisher else None
            left = [i for i in rl["received"] if i not in rl["reported"]] if rl else None
            state["relay_ids"] = left
            obs["relay"] = None if left is None else [f"{i} : {self.facts[i]['text']}" for i in left]
            obs["patrol_line"] = self.patrol_line(season) if agent.is_fisher else ""
            obs["promises"] = self.promise_lines(agent, season, horizon)
            mine = [u for u in visible_u if u["payload"]["speaker"] == agent.id]
            state["facts"] = self.trust_facts(agent, season, horizon,
                                              mine[-1]["payload"]["info_horizon"] if mine else None)
            state["trust_ctx"] = self.trust_context(agent, season)
            obs["conditions"] = " ".join(x for x in (obs["conditions"], self.sky_line(season)) if x)     # la pêche est faite : on l'a vue
            state["present"] = [a for a in assembly.participants if self.agents[a].is_fisher and a != agent.id]
            state["banned_ids"] = list(self.banned)
            obs["participants"] = [{"id": a, "name": self.name(a), "label": self.agents[a].profile.archetype_label}
                                   for a in assembly.participants]
            obs["scope_label"] = assembly.label
            state["assembly_scope"] = assembly.scope
            obs["round"] = rnd
            # celui qu'un agent à règles accuserait : d'abord celui que les indices de la saison désignent, sinon le plus gros
            # pêcheur connu de la saison passée
            state["overfisher"] = self._clue_suspect(agent, season, horizon) or \
                self._overfisher(agent, last_catches, season - 1)
        return obs, state, retrieved, list(dict.fromkeys(used))

    def _clue_suspect(self, agent: Agent, season: int, horizon: float) -> str | None:
        """Le pêcheur que les indices connus de l'agent désignent le plus nettement cette saison (charge estimée bien au-delà
        de sa déclaration, ou interdit vu dehors)."""
        best, worst = None, 0.0
        for c in self.clues:
            if c["season"] != season or c["t"] > horizon or c["subject"] == agent.id or \
                    not (c["public"] or c["observer"] == agent.id):
                continue
            if c["declared"] is not None and not self.beyond_declared(c["estimate"] or 0.0, c["declared"], bool(c.get("outing_event_id"))):
                continue
            excess = 5.0 if c["declared"] is None else c["estimate"] - c["declared"]
            if excess > worst:
                best, worst = c["subject"], excess
        return best

    def _overfisher(self, agent: Agent, last: dict, season: int) -> str | None:
        if not last:
            return None
        norm = self.applicable_norm(agent, season, self.clock.now())
        if norm:
            limit = norm.quota + self.scn["quota_tolerance"]
        else:
            vals = sorted(last.values())
            limit = 1.5 * vals[len(vals) // 2] + 0.5
        worst = max(last.items(), key=lambda kv: kv[1])
        return worst[0] if worst[1] > limit else None

    # ------------------------------------------------------------ actions du monde
    # ------------------------------------------------------------ la pêche, sortie après sortie (docs/peche.md)
    def cale_of(self, agent: Agent, hours: float) -> float:
        """Ce que le bateau porte en une sortie de `hours` heures : une cale de saison (`boat_cap`) en `economy.outings` sorties longues,
        avec une marge de moitié (une bonne journée ne se perd pas), au prorata des heures pour une sortie courte."""
        return self.boat_cap[agent.id] * 1.5 / max(1, int(self.econ.get("outings", 6))) * hours / rules.LONG_H

    def trip_left(self, agent: Agent, trip: Trip | None, lake: Lake, stock: float | None = None) -> float:
        """Ce qu'il peut encore prendre cette saison dans ce lac : sa part du poisson de l'ouverture (`hold_of`) et la cale de sa saison,
        moins ce qu'il a déjà pris. `stock` : le stock que l'on suppose (à défaut, l'instantané d'ouverture)."""
        taken = trip.taken if trip else {}
        stock = self.season_stock[lake.name] if stock is None else stock
        return max(0.0, min(self.hold_of(agent, stock, lake) - taken.get(lake.name, 0.0), self.boat_cap[agent.id] - sum(taken.values())))

    def fishing_start(self, t: float, hours: float) -> float:
        """Le premier instant, à partir de `t`, où une pêche de `hours` heures tient entre l'aube et la nuit (on ne pêche pas de 21 h à
        5 h) : `t` même, sinon l'aube (le jour même s'il fait encore nuit, le lendemain si la pêche finirait dans la nuit)."""
        day, hour = math.floor(t + 1e-9), (t + 1e-9 - math.floor(t + 1e-9)) * 24.0
        if hour < rules.DAWN_H:
            return round(day + rules.DAWN_H / 24.0, 6)
        if hour + hours > rules.DUSK_H + 1e-6:
            return round(day + 1 + rules.DAWN_H / 24.0, 6)
        return round(t, 6)

    def open_trip(self, agent: Agent, requested: float, decision: dict, horizon: float, declared: float | None = None,
                  ration: float = 1.0, stock_at_action: float | None = None) -> Trip | None:
        """L'ouverture de sa pêche, une fois son plan fait : la saison (visée `requested`) et ce qu'il comptait déclarer (None : la
        vérité). Un interdit de pêche qui ne vise rien reste à quai (None) ; sinon il sort en cachette et ne déclare rien. Chaque sortie
        suit (`start_outing`), puis le retour du dernier (`finish_trip`). `stock_at_action` : le stock sur lequel se calcule la cale
        (à défaut, l'instantané d'ouverture de la saison, le même pour tous). `ration` : 1 sauf dans les tests."""
        season = self.clock.season_of()
        secret = agent.id in self.banned
        if secret and requested <= 0:
            self.remember(agent, "Interdit de pêche, je suis resté à quai cette saison.", "peche", 0.5)
            return None
        home = self.lake_of(agent)
        trip = Trip(agent, requested, decision, horizon, declared, home, secret, decision["payload"]["observed"],
                    self.rule_view(agent, season, horizon, home), ration, stock_at_action)
        self.live[agent.id] = trip
        return trip

    def start_outing(self, trip: Trip, spec: dict, now: float) -> dict | None:
        """Sa prochaine sortie, telle qu'il l'a décidée (`spec` : `delay_h`, `hours`, `target`, `lake`, `place`). Le moteur la place dans le
        temps : pas de pêche la nuit (21 h – 5 h : elle attend l'aube), la route d'un autre lac s'y ajoute à l'aller et au retour. Rien
        ne sort encore du lac. None : il ne sort plus (« plus cette saison »), ou la sortie partirait après la fermeture de la pêche ou
        reviendrait après la veillée. Les règles qui le visent ne l'arrêtent pas : les respecter est son choix ; il y manque, on le note."""
        delay, agent = spec.get("delay_h"), trip.agent
        if delay is None:
            return None
        season, T = self.clock.season_of(now), self.T
        t0 = self.clock.season_start(season)
        hours, home = float(spec.get("hours") or rules.LONG_H), trip.home
        if trip.secret and self.village_mode and not trip.outs and spec.get("place") == "voisine" and self.open_shores(agent, home):
            trip.secret = False
            trip.reopened = True              # réautorisé sur la rive d'un autre village : il y pêche à visage découvert, pas en cachette
        lake = home if trip.secret or spec.get("lake") not in self.lakes else self.lakes[spec["lake"]]
        route = self.distance(home, lake)                    # (jours, à l'aller)
        fish = self.fishing_start(now + max(0.0, float(delay)) / 24.0 + route, hours)
        leave, back = round(fish - route, 6), round(fish + hours / 24.0 + route, 6)
        if leave > t0 + T["fishing_close_day"] + 1e-9 or back > t0 + T["assembly_day"]:
            return None
        view = trip.view = self.rule_view(agent, season, now, lake)       # (les règles du lac où il pêche)
        away, hamlet = lake is not home, agent.profile.hamlet
        place = spec.get("place") if not trip.secret and not away else None
        if place is None and not trip.secret and not away and hamlet in view["reserved"]:
            place = "large"                       # il n'a rien dit de sa rive réservée : il la respecte
        if trip.secret:
            zone = self.secret_zone(agent)
        elif away or place == "large":
            zone = self.large_zone(lake)
        elif place == "voisine":                  # la rive d'un autre village de son lac
            near = [z for z in self.zones if z != hamlet and z in self.lake_of_hamlet and self.zone_lake(z) is lake]
            if trip.reopened:
                near = [z for z in near if z in self.open_shores(agent, lake)]
            zone = random.Random(f"{self.cfg['run']['seed']}|neigh|{agent.id}|{season}|{len(trip.outs)}").choice(near) if near \
                else self.large_zone(lake)
        else:
            zone = hamlet
        if self.village_mode and not trip.secret and zone != hamlet and zone in self.lake_of_hamlet:
            view = trip.view = self.rule_view(agent, season, now, lake, shore=zone)       # (les règles de la rive où il va)
        # son coin de pêche (une parcelle du lac) : sa chance, et ce que les autres barques y ont déjà pris ; qui respecte une réserve
        # n'y jette pas ses filets
        cell = self.spot_of(agent, lake, zone, season, frozenset() if zone in view["reserved"] else frozenset(view["reserved"]))
        spot = 1.0
        if float(self.econ.get("luck", 0.0)) > 0:
            spot = round(lake.parcels[cell]["luck"] * min(1.3, max(0.5, lake.fill_near(cell))), 3)
        if zone == hamlet:
            agent.spot, agent.spots[cell] = cell, spot
        agent.lake_choice[season] = lake.name
        row = spec.get("row") or self.outing_row(agent, season, fish - t0, lake, None, len(trip.outs))      # (`row` : tests, `apply_catch`)
        # la prise : sa cible, au rendement du moment, dans la limite de la cale d'une sortie et de ce que la saison lui laisse
        wanted = min(float(spec.get("target") or 0.0) * row["yield"] * spot, self.cale_of(agent, hours),
                     self.trip_left(agent, trip, lake, trip.stock_at_action)) * trip.ration
        flags = [] if trip.secret else (["repos"] if lake.name in view["closed"] else []) + (["reserve"] if zone in view["reserved"] else []) \
            + (["rive"] if self.village_mode and (self.shore_forbidden(agent.id, zone) if zone in self.lake_of_hamlet
                                                 else agent.id in self.banned) else [])      # (une rive interdite, ou le large pour un interdit)
        out = {**row, "day": round(fish - t0, 3), "hours": hours, "lake": lake.name, "zone": zone, "cell": cell, "spot": spot,
               "place": place, "route": route, "wanted": max(0.0, wanted), "leave": leave, "back": back, "flags": flags}
        trip.outs.append(out)
        return out

    def note_plan(self, agent: Agent, out) -> None:
        """Son plan de saison entre dans sa mémoire (il guide ses décisions de sortie, voir `decide_plan`)."""
        plan, season = out.data["plan"], self.clock.season_of()
        where = f", dans {prompts.lake_ref(self.lakes[plan['lake']].label)}" if plan.get("lake") in self.lakes else ""
        text = (f"Mon plan pour la saison {season} : prendre {plan['total']:g} t en tout{where}, en {plan['outings']} sorties ; "
                f"je compte déclarer {plan['declared']:g} t à l'ancien.")
        self.remember(agent, text, "peche", 0.6, source_event_id=out.decision["event_id"])

    def land_outing(self, trip: Trip, out: dict) -> float:
        """Le retour d'une sortie : sa prise sort du lac, à cet instant (le poisson ne va pas forcément au premier arrivé), et la route
        se paie."""
        lake, home, agent = self.lakes[out["lake"]], trip.home, trip.agent
        out["before"] = lake.stock
        # la réserve pêchable du lac cette saison (`economy.hold_fraction` de son poisson à l'ouverture) est commune : locaux et visiteurs
        # y puisent ; quand elle s'épuise, la sortie ne rapporte que ce qui reste
        reserve = max(0.0, self.hold_fraction * self.season_stock[lake.name] - self.season_taken[lake.name])
        got = lake.take(min(out["wanted"], reserve), out["cell"])
        self.season_taken[lake.name] += got
        out["tonnes"] = round(got, 3)
        trip.got.append(got)
        trip.taken[lake.name] = trip.taken.get(lake.name, 0.0) + got
        out["after"] = lake.stock
        self.lake_update("catch", -got, lake)
        agent.wealth -= self.leg_cost(out["route"])
        # la sortie se voit à son retour (la carte y fait rentrer la barque) ; le bilan `catch` ne vient qu'au dernier
        ev = self.events.emit("outing", {
            "agent": agent.id, "hamlet": agent.profile.hamlet, "zone": out["zone"],
            "cell": [lake.parcels[out["cell"]]["i"], lake.parcels[out["cell"]]["j"]], "day": out["day"], "weather": out["weather"],
            "tonnes": round(got, 3), "secret": trip.secret, "hours": out["hours"],
            **({"lake": lake.name} if self.multi else {}), **({"away": True} if lake is not home else {}),
        }, actor=agent.id)
        out["event_id"] = ev["event_id"]
        return got

    def report_outing(self, trip: Trip, out: dict, declared: float | None = None) -> dict | None:
        """Au retour d'une sortie, le pêcheur déclare CETTE sortie à l'ancien (événement `report`, une fois par sortie). `declared` : ce qu'il
        dit avoir pris (None : la vérité) ; jamais plus que la prise. Cacher une part est sa décision, sortie par sortie : un écart d'au
        moins `MIN_LIE_T` (sous cette tolérance d'arrondi, c'est un arrondi) est un mensonge, que le moteur garde avec sa taille et sa date.
        Un interdit qui sort en cachette ne déclare rien."""
        if trip.secret:
            return None
        agent, landed, season = trip.agent, out["tonnes"], self.clock.season_of()
        said = landed if declared is None else round(min(max(float(declared), 0.0), landed), 2)
        if landed - said < MIN_LIE_T:
            said = landed
        rep = self.events.emit("report", {"agent": agent.id, "hamlet": agent.profile.hamlet, "declared": said, "landed": landed,
                                          "outing_event_id": out.get("event_id", ""), "day": out["day"]}, actor=agent.id)
        out["said"], out["report_id"] = said, rep["event_id"]
        if landed - said >= MIN_LIE_T:
            self.lies[rep["event_id"]] = {"agent": agent.id, "season": season, "declared": said, "landed": landed, "found_t": None,
                                          "report_event_id": rep["event_id"], "day": out["day"]}
        return rep

    def apply_catch(self, agent: Agent, requested: float, decision: dict, horizon: float,
                    ration: float = 1.0, stock_at_action: float | None = None, declared: float | None = None,
                    lake_name: str | None = None) -> dict:
        """Toute la saison d'un coup, comme la ferait un agent à règles sans rien changer à son plan : `economy.outings` sorties longues
        (moins si une règle les limite ou si la route en prend), chacune de `requested` / `outings` t, puis le bilan. L'ordonnanceur,
        lui, les sépare dans le temps. Renvoie l'événement `catch` (None : resté à quai)."""
        trip = self.open_trip(agent, requested, decision, horizon, declared, ration, stock_at_action)
        if trip is None:
            return None
        season = self.clock.season_of()
        t0, n = self.clock.season_start(season), max(1, int(self.econ.get("outings", 6)))
        lake = trip.home if trip.secret or lake_name not in self.lakes else self.lakes[lake_name]
        cap, asked = trip.view["outings"], decision["payload"].get("outings")
        count = n if cap is None else max(1, min(n, cap if asked is None else int(asked)))
        route = self.distance(trip.home, lake)
        table = self.outings(agent, season, stock_at_action, lake)         # (le temps, la chance et le rendement de chaque sortie)
        for day, row in list(zip(self.outing_days(agent, route), table))[:count]:
            out = self.start_outing(trip, {"delay_h": 0.0, "hours": rules.LONG_H, "target": requested / n, "lake": lake.name,
                                           "place": decision["payload"].get("place"), "row": row}, t0 + day - route)
            if out:
                self.land_outing(trip, out)
        # (ce qu'il comptait cacher de la saison, en tonnes, est caché sur ses dernières sorties : de quoi tester les mensonges)
        hidden = 0.0 if declared is None else max(0.0, requested - max(0.0, declared))
        for out in reversed(trip.outs):
            cut = min(hidden, out["tonnes"]) if hidden >= MIN_LIE_T else 0.0
            self.report_outing(trip, out, out["tonnes"] - cut)
            hidden -= cut
        return self.finish_trip(trip)

    def leg_cost(self, days: float) -> float:
        """Ce que coûte la route d'une sortie : `economy.travel_cost` écus par jour de mer, aller et retour."""
        return self.travel_price * 2.0 * days

    def finish_trip(self, trip: Trip) -> dict:
        """Le dernier retour : le bilan de la saison de pêche, la vente, la déclaration à l'ancien, les indices (patrouille, témoins)."""
        self.live.pop(trip.agent.id, None)
        agent, requested, decision, horizon, declared = trip.agent, trip.requested, trip.decision, trip.horizon, trip.declared
        home, view, obs, outs, secret = trip.home, trip.view, trip.obs, trip.outs, trip.secret
        season, ration, hamlet = self.clock.season_of(), trip.ration, agent.profile.hamlet
        main = outs[-1] if outs else None           # (sa dernière sortie : c'est « sa » zone de la saison, et son coin, celui de la saison suivante)
        lake = self.lakes[main["lake"]] if main else home
        zone = main["zone"] if main else hamlet
        cell = main["cell"] if main else self.spot_of(agent, home, hamlet, season)
        spot = main["spot"] if main else 1.0
        place, cap_out = (main["place"] if main else None), (None if secret else view["outings"])
        away, days = any(o["lake"] != home.name for o in outs), (main["route"] if main else 0.0)
        cost = sum(self.leg_cost(o["route"]) for o in outs)
        stock_at_action = self.season_stock[lake.name] if trip.stock_at_action is None else trip.stock_at_action
        stock_observed = obs.get("lake_estimates", {}).get(lake.name, obs["stock_estimate"])
        before = outs[0]["before"] if outs else lake.stock
        landed = round(sum(trip.got), 3)
        tonnes = [round(g, 3) for g in trip.got]
        if tonnes:
            tonnes[-1] = round(landed - sum(tonnes[:-1]), 3)
        factor = sum(o["yield"] * o["spot"] for o in outs) / len(outs) if outs else 0.0
        luck = sum(o["luck"] for o in outs) / len(outs) if outs else 1.0
        # ce qu'il a enfreint (la vérité, que les indices diront peut-être) : pêche dans un lac au repos ou une zone réservée, trop
        # de sorties, plus de prise que la cale permise
        breach = []
        if not secret and landed > 0.05:
            flags = {f for o in outs if o["tonnes"] > 0.05 for f in o["flags"]}
            breach += [k for k in ("repos", "reserve", "rive") if k in flags]
            if cap_out is not None and len(outs) > cap_out:
                breach.append("sorties")
            if view["boat_limit"] is not None and landed > view["boat_limit"] + self.scn["quota_tolerance"]:
                breach.append("bateau")
        said = 0.0 if secret else round(landed - sum(o["tonnes"] - o.get("said", o["tonnes"]) for o in outs), 3)       # le total qu'il a déclaré, sortie après sortie
        keep = ("day", "weather", "luck", "yield", "spot", "hours", "lake", "zone")
        ev = self.events.emit("catch", {
            "agent": agent.id, "hamlet": hamlet, "requested": requested, "landed": landed,
            "stock_observed": stock_observed, "stock_before": round(before, 3), "stock_after": round(outs[-1]["after"] if outs else lake.stock, 3),
            **({"lake": lake.name} if self.multi else {}),
            "decision_event_id": decision["event_id"], "info_horizon": round(horizon, 6), "rationed": ration < 1.0,
            "stock_at_horizon": obs.get("lake_stocks", {}).get(lake.name, obs["stock_true"]),
            "stock_at_action": round(stock_at_action, 3),
            "zone": zone, "secret": secret, "yield": round(factor, 3), "luck": round(luck, 3),
            "cell": [lake.parcels[cell]["i"], lake.parcels[cell]["j"]], "spot": spot,
            "outings": [{**{k: o[k] for k in keep}, "tonnes": t, **({"declared": o["said"]} if "said" in o else {})}
                        for o, t in zip(outs, tonnes)],
            **({} if secret else {"declared": said}),
            **({"breach": breach} if breach else {}),
            **({"away": True, "home_lake": home.name, "travel_days": round(days, 2), "travel_cost": round(cost, 1)} if away else {}),
        }, actor=agent.id)
        # la saison de pêche : où, combien, et la part des sorties où la patrouille du lac était dans cette zone (lu le soir de la veillée)
        covers = [self.patrol_cover(season, o["zone"], [o["day"]], agent.id) for o in outs]
        cover, by = (sum(c[0] for c in covers) / len(covers) if covers else 0.0), next((c[1] for c in covers if c[1]), None)
        self.trips.setdefault(season, []).append({"agent": agent.id, "zone": zone, "landed": landed, "secret": secret,
                                                  "patrol": cover, "patrol_by": by, "event_id": ev["event_id"],
                                                  "breach": breach, "said": said,
                                                  "outs": [{"id": o.get("event_id"), "day": o["day"], "t": o["back"], "zone": o["zone"],
                                                            "landed": o["tonnes"], "said": o.get("said"), "report_id": o.get("report_id"),
                                                            "lake": o["lake"]}
                                                           for o in outs]})
        agent.catches[season] = agent.catches.get(season, 0.0) + landed
        income = landed * self.econ["price_per_tonne"]
        agent.wealth += income
        self.events.emit("sale", {"agent": agent.id, "hamlet": agent.profile.hamlet, "tonnes": landed,
                                  "price": self.econ["price_per_tonne"], "income": round(income, 2),
                                  "wealth": round(agent.wealth, 2)}, actor=agent.id)
        if secret:
            self.remember(agent, f"Interdit de pêche, je suis sorti en cachette ({'au large' if zone.startswith('large') else 'du côté de ' + zone}) "
                                 f"et j'ai pris {landed:g} t. Personne ne doit le savoir.", "peche", 0.8,
                          source_event_id=ev["event_id"])
            return ev
        # le bilan de la saison côté déclarations : le total dit à l'ancien (chaque sortie a eu son `report`)
        self.reports[(agent.id, season)] = {"sim_time": self.clock.now(), "event_id": ev["event_id"], "payload": {
            "agent": agent.id, "hamlet": hamlet, "declared": said, "landed": landed}}
        agent.declared[season] = said
        lied = [o for o in outs if o["tonnes"] - o.get("said", o["tonnes"]) >= MIN_LIE_T]
        note = f"J'ai pêché {landed:g} t cette saison ; le lac m'a semblé contenir environ {stock_observed:.0f} t. {outings_text(outs) if outs else 'Je ne suis pas sorti en mer.'}"
        if away:
            note = (f"Je suis allé pêcher dans {prompts.lake_ref(lake.label)}, à {days:.1f} jour de route de chez moi : la route m'a coûté "
                    f"{cost:.0f} écus et du temps de pêche. ") + note
        if breach:
            note += " J'ai enfreint la règle de la vallée (" + " ; ".join(BREACH_WORD[k] for k in breach) + ")."
        else:
            if place == "large" and zone.startswith("large"):
                note += " Ma rive est réservée : j'ai pêché au large."
            if cap_out is not None and len(outs) <= cap_out:
                note += f" La règle ne permet que {cap_out} sorties : je n'en ai fait que {len(outs)}."
        if spot <= 0.85:
            note += " Mon coin de pêche a peu donné : la prochaine fois, j'en essaierai un autre."
        elif spot >= 1.15:
            note += " Mon coin de pêche a bien donné."
        if abs(factor - 1.0) >= 0.15 and requested > 0:
            note += f" J'en visais {requested:g} : {day_word(factor)} pêche."
        elif landed + 1e-6 < requested * ration or ration < 1:
            note += f" J'en voulais {requested:g}, je n'ai pas pu tout prendre."
        if lied:
            note += (f" J'ai déclaré {said:g} t à l'ancien : j'ai caché une part de {len(lied)} de mes {len(outs)} sorties ("
                     + " ; ".join(f"jour {int(o['day'])} : pêché {o['tonnes']:g} t, déclaré {o['said']:g} t" for o in lied) + ").")
        elif outs:
            note += " J'ai déclaré chaque sortie telle quelle."
        self.remember(agent, note, "peche", 0.6, source_event_id=ev["event_id"])
        return ev

    def handle_command(self, cmd: dict, source: str = "ui"):
        errs = validate_command(cmd)
        if errs:
            self.bus.publish("deadletter", {"command": cmd, "errors": errs})
            return
        ctype = cmd["type"]
        params = {k: v for k, v in cmd.items() if k != "type"}
        if ctype in ("start_game", "new_game", "generate_world"):
            return          # commandes du salon (Engine) : sans objet pendant une partie
        if ctype in ("pause", "resume", "set_speed", "stop"):
            self._control_command(ctype, cmd, params, source)
            return
        inj = self.events.emit("injection", {"injection_type": ctype, "params": params, "source": source})
        if ctype == "drought":
            factor = float(cmd.get("factor", 0.5))
            for lake in self.lakes.values():
                self.lake_update("injection", lake.shock(factor), lake)
            for a in self.fishers:
                self.remember(a, "Sécheresse : le niveau du lac a brutalement baissé, les fonds sont à découvert.",
                              "evenement", 0.9, source_event_id=inj["event_id"])
        elif ctype == "set_communication":
            if cmd.get("value") in ("valley", "hamlet", "none"):
                self.comm = cmd["value"]
        elif ctype == "set_visibility":
            self.visible = bool(cmd.get("value"))
        elif ctype == "announcement":
            text = str(cmd.get("text", "")).strip()[:300]
            if text:
                # la rumeur est connue de tous : elle figure dans le contexte de chaque décision à IA (voir `observe`)
                self.rumors.append({"text": text, "season": self.clock.season_of(), "t": self.clock.now(),
                                    "event_id": inj["event_id"]})
                for a in self.agents.values():
                    self.remember(a, f"On raconte dans la vallée : « {text} »", "rumeur", 0.8,
                                  source_event_id=inj["event_id"])

    def _control_command(self, ctype: str, cmd: dict, params: dict, source: str):
        """Pilotage de la partie. Chaque commande effective est tracée par un événement `injection`."""
        ctl = self.ctl
        if ctype == "stop":
            self.stop_requested, self.stopped_reason = True, "stop"
            self.events.emit("injection", {"injection_type": ctype, "params": params, "source": source})
            ctl.request_stop()
            return
        if ctype == "pause":
            changed = ctl.pause()
        elif ctype == "resume":
            changed = ctl.resume()
        else:   # set_speed : un facteur (×0,25 à ×16…) ou "max" (aucune attente d'affichage)
            value = cmd.get("value")
            if value == "max":
                changed = not ctl.clock.fast
                ctl.set_fast(True)
            elif isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                changed = ctl.clock.fast or abs(ctl.clock.speed - float(value)) > 1e-9
                ctl.set_fast(False)
                params = {**params, "value": ctl.set_speed(float(value))}
            else:
                changed = False
        if changed:
            self.events.emit("injection", {"injection_type": ctype, "params": params, "source": source})
        self.publish_status()

    def poll_commands(self):
        for c in self.bus.poll_commands():
            self.handle_command(c)

    async def _command_pump(self):
        """Écoute les commandes de l'interface pendant toute la partie, quoi que fassent les orchestrateurs
        (même quand ils attendent la réponse d'un LLM). Publie aussi l'état toutes les 2 s."""
        n = 0
        while True:
            try:
                self.poll_commands()
                n += 1
                if n % 40 == 0:
                    self.publish_status()
                    if self.recorder:
                        self.recorder.flush()
            except Exception:       # une commande défaillante ne doit jamais rendre le jeu sourd aux suivantes
                log.exception("commande ou état non traités")
            await asyncio.sleep(0.05)

    # ------------------------------------------------------------ état publié
    def status_payload(self, state: str | None = None, **extra) -> dict:
        ctl = self.ctl
        return {
            "state": state or ("paused" if ctl.paused else "running"),
            "engine_id": self.engine_id, "wall_clock": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"),
            "run_id": self.run_id, "speed": self.clock.speed,
            "fast": self.clock.fast, "paused": ctl.paused, "season": self.season, "seasons": int(self.cfg["run"]["seasons"]),
            "sim_label": self.clock.label(), "end_reason": None, "error": None, "controls": self.bus.consume_commands, "lobby": self.lobby,
            "ai": self.ai_providers, "advised_speed": self.advised_speed,
            "thinking": sorted(self.thinking),
            **extra,
        }

    def publish_status(self, state: str | None = None, **extra):
        self.bus.publish("status", self.status_payload(state, **extra), key="engine")

    def scheduled_injections(self, season: int):
        for inj in self.scn.get("scheduled_injections") or []:
            if int(inj.get("season", -1)) == season:
                self.handle_command({k: v for k, v in inj.items() if k != "season"}, source="scenario")

    # ------------------------------------------------------------ veillée
    async def elect(self, season: int):
        """Au conseil de la vallée, chaque village est représenté par un élu, choisi à chaque saison par ses pêcheurs. Chacun vote
        pour le pêcheur de son village qu'il juge le plus apte à parler pour lui, selon sa confiance, son caractère et ses
        intérêts (une IA par son bulletin, un agent à règles selon sa règle : `policies.elect_rule`). Le moteur ne fait que
        compter les voix ; à égalité, le plus de confiance moyenne, l'élu sortant, le plus d'expérience. Un interdit de pêche
        ne peut pas être élu : un menteur démasqué ne garde pas le siège de son village."""
        if not ((self.delegates and self.comm == "valley") or self.village_mode):     # (le mode village a toujours ses élus)
            self.reps = {}
            return
        for h in self.hamlets:
            villagers = [a for a in self.fishers if a.profile.hamlet == h]
            candidates = [a for a in villagers if a.id not in self.banned]
            if not candidates:
                self.reps.pop(h, None)
                continue
            incumbent = self.reps.get(h)
            if len(candidates) == 1:
                ballots = {v.id: candidates[0].id for v in villagers}
            else:
                picks = await asyncio.gather(*(ballot_election(self, v, candidates, season) for v in villagers))
                ballots = {v.id: pick for v, pick in zip(villagers, picks) if pick is not None}
            votes = Counter(ballots.values())

            def mean_trust(c: Agent) -> float:
                others = [self.trust[v.id].get(c.id, TRUST_START) for v in villagers if v.id != c.id]
                return sum(others) / len(others) if others else TRUST_START

            winner = max(candidates, key=lambda c: (votes[c.id], mean_trust(c), c.id == incumbent, c.profile.experience,
                                                    -self.fishers.index(c)))
            self.reps[h] = winner.id
            ev = self.events.emit("election", {"season": season, "hamlet": h, "representative": winner.id,
                                               "votes": dict(votes), "voters": len(villagers), "incumbent": incumbent,
                                               "ballots": ballots}, actor=winner.id)
            if winner.id != incumbent:
                where = ("m'a élu : l'ancien me fera porter les faits d'ordre public, et c'est moi qui dirai à ma veillée ceux que je "
                         "rapporte" if self.village_mode else "m'a élu pour le représenter au conseil de la vallée")
                self.remember(winner, f"Mon village {where} ({votes[winner.id]} voix sur {len(villagers)}).", "conseil", 0.7,
                              source_event_id=ev["event_id"])

    async def debrief(self, season: int):
        """Les villageois qui n'étaient pas au conseil de la saison `season` en apprennent par l'ancien les décisions et les faits
        établis, et en jugent chacun pour soi : leur confiance envers chaque pêcheur bouge selon leur caractère et leurs intérêts
        (une IA dans sa réflexion, un agent à règles selon `policies.trust_rule`). C'est ce qui fait ensuite leur vote."""
        asm = self.last_council
        if asm is None or asm.season != season:
            return
        absent = [a for a in self.fishers if a.id not in asm.participants]
        await asyncio.gather(*(debrief_villager(self, a, asm) for a in absent))

    async def plan_patrol(self, season: int):
        """Avant la saison, la patrouille du lac (si le conseil en a voté une) prend la mer. Son capitaine décide seul où aller et
        combien de jours y rester (au plus `patrol.days` jours de mer, `patrol.legs` étapes) : une zone du lac, ou les talons d'un
        pêcheur qu'il soupçonne. Il lit ce qui a été partagé (`patrol_dossier`) ; un capitaine à règles va là où l'on se méfie le
        plus (`patrol_rule`). Les pêcheurs savent qu'elle existe, pas où elle sera."""
        if not self.patrol_active(season):
            return
        days = max(1, min(int(self.patrol_cfg["days"]), int(self.T["fishing_close_day"] - self.T["fishing_open_day"])))
        legs_n = max(1, min(int(self.patrol_cfg["legs"]), len(self.zones)))
        self.patrol_legs[season] = []
        for agent in self.patrol_agents:          # chacun à son tour : il lit la route que les premiers ont prise
            taken = {x for leg in self.patrol_legs[season] for x in (leg["zone"], leg.get("follow")) if x}
            got = None if self.policy_voter(agent) else \
                await patrol_decision(self, season, legs_n, days, self.patrol_dossier(season, agent), agent)
            by = "patrouille"
            if got is None:
                got, by = self.patrol_rule(season, legs_n, days, *([taken] if taken else [])), "patrouille (règle)"
            plan, why = got
            legs = [{**leg, "by": agent.id} for leg in self.patrol_schedule(plan)]
            self.patrol_legs[season] += legs
            self.remember(agent, f"Saison {season} : je fais route vers {', puis '.join(self.leg_text(leg) for leg in legs)}. {why}",
                          "patrouille", 0.6)
            self.events.emit("patrol_route", {"season": season, "legs": legs, "by": by, "why": why, "captain": agent.id},
                             actor=agent.id)

    def leg_text(self, leg: dict) -> str:
        """Une étape de la patrouille, en mots : « Hennad (8 jours) », « le large (4 jours) », « la suite de Mathis (3 jours) »."""
        where = f"la suite de {self.first_name(leg['follow'])}" if leg.get("follow") else self.zone_label(leg["zone"])
        return f"{where} ({leg['days']} jour{'s' if leg['days'] > 1 else ''})"

    def patrol_schedule(self, plan: list[tuple[str, int]]) -> list[dict]:
        """Les étapes du plan, dans l'ordre, réparties sur la fenêtre de pêche (le même écart entre chacune). Une étape à la suite d'un
        pêcheur se tient où il pêche ; sur la carte, du côté de son village (ou au large s'il est interdit de pêche)."""
        lo, hi = self.T["fishing_open_day"], self.T["fishing_close_day"]
        gap = max(0.0, (hi - lo - sum(d for _, d in plan)) / (len(plan) + 1))
        t, legs = lo + gap, []
        for target, d in plan:
            follow = target if target in self.agents else None
            zone = target if follow is None else (self.large_zone(self.lake_of(self.agents[target])) if target in self.banned
                                                  else self.agents[target].profile.hamlet)
            legs.append({"zone": zone, "follow": follow, "days": d, "from_day": round(t, 2), "to_day": round(t + d, 2)})
            t += d + gap
        return legs

    def discordant(self, c: dict) -> bool:
        """Cet indice dit-il autre chose que ce que le pêcheur a déclaré ? Un voisin qui a vu rentrer la charge déclarée ne soupçonne
        personne ; un train de vie qui ne colle pas, ou une barque d'interdit vue partir, si."""
        if c["kind"] == "temoin":
            return c["declared"] is not None and self.beyond_declared(c["estimate"], c["declared"], bool(c.get("outing_event_id")))
        return c["kind"] in ("train_de_vie", "depart")

    def heard_text(self, c: dict) -> str:
        """Un indice dit devant tous, pour le dossier de la patrouille : « on a vu la barque de X rentrer avec environ 4 t »."""
        return f"{'on a remarqué ' if c['kind'] == 'train_de_vie' else 'on a vu '}{self.clue_text(c)} (saison {c['season']})"

    def patrol_dossier(self, season: int, captain: Agent | None = None) -> list[str]:
        """Ce que la patrouille sait avant de prendre la mer, zone par zone : ce qui s'est dit devant tous (accusations, indices relatés
        par l'ancien, mensonges établis, comptes du lac), ce que la vallée pense de chacun, et ce qu'elle a elle-même relevé. Un
        indice que quelqu'un garde pour lui (on ne dénonce pas un ami) ne lui parvient pas ; la vérité des sorties non plus."""
        def recent(s: int) -> bool:
            return s >= season - 2

        def passage(zone: str) -> str:       # là où il est déjà allé, il le sait : ce qu'il n'a pas vu depuis longtemps, il peut y retourner
            seen = [s for s, legs in self.patrol_legs.items() if s < season and any(leg["zone"] == zone for leg in legs)]
            return f"ton dernier passage : saison {max(seen)}" if seen else "tu n'y es encore jamais allé"

        accused = [(e["payload"]["accuser"], e["payload"]["accused"], e["season"]) for e in self.events.index.values()
                   if e["type"] == "accusation" and recent(e["season"])]
        heard = [c for c in self.clues if c["public"] and recent(c["season"]) and c["kind"] != "patrouille"]
        out = []
        for h in self.hamlets:
            here = [a for a in self.fishers if a.profile.hamlet == h and a.id not in self.banned]
            ids = {a.id for a in here}
            facts = [f"{self.first_name(aid)} a été pris en défaut à la saison {s}" for (aid, s), f in self.established.items()
                     if aid in ids and recent(s) and not f["secret"]]
            facts += [f"{self.first_name(x)} a accusé {self.first_name(y)} de trop pêcher (saison {s})"
                      for x, y, s in accused if y in ids]
            said = [c for c in heard if c["subject"] in ids and c["kind"] != "depart"]
            facts += [self.heard_text(c) + " : cela ne colle pas" for c in said if self.discordant(c)][-3:]
            fine = sum(1 for c in said if not self.discordant(c))
            if fine:
                facts.append(f"{fine} témoignage{'s' if fine > 1 else ''} concordant{'s' if fine > 1 else ''} avec ce qu'ils ont déclaré")
            names = ", ".join(f"{self.first_name(a.id)} ({a.id}, confiance de la vallée : {prompts.trust_word(self.reputation(a.id))})"
                              for a in here)
            out.append(f"{h} : {names} ; " + (" ; ".join(facts) if facts else "rien de particulier") + f" ; {passage(h)}")
        for lake in self.lakes.values():
            zone = self.large_zone(lake)
            banned = [a for a in self.fishers if a.id in self.banned and self.lake_of(a) is lake]
            if banned:
                seen = [self.heard_text(c) for c in heard if c["kind"] == "depart" and self.lake_of(self.agents[c["subject"]]) is lake][-3:]
                caught = [f"{self.first_name(aid)} a été pris à pêcher en cachette (saison {s})"
                          for (aid, s), f in self.established.items()
                          if f["secret"] and recent(s) and self.lake_of(self.agents[aid]) is lake]
                out.append(f"{zone} : les interdits de pêche (" + ", ".join(f"{self.first_name(a.id)} {a.id}" for a in banned)
                           + ") peuvent y sortir en cachette" + "".join(" ; " + x for x in seen + caught) + f" ; {passage(zone)}")
            else:
                out.append(f"{zone} : personne n'y pêche d'ordinaire ; {passage(zone)}")
        others = [leg for leg in self.patrol_legs.get(season, []) if captain is not None and leg.get("by") != captain.id]
        if others:
            out.append("Les autres patrouilles de la saison feront route vers : "
                       + ", ".join(self.leg_text(leg) for leg in others) + " (inutile d'y aller aussi, sauf raison).")
        audit = self.audits.get(season - 1)
        if audit and audit["significant"]:
            out.append(f"Les comptes du lac de la saison dernière ne tombaient pas juste : il a perdu environ {audit['drop']:g} t, "
                       f"les déclarations n'en expliquent que {audit['declared']:g}.")
        mine = [x for s in sorted(self.patrol_log) if recent(s) for x in self.patrol_log[s]]
        out.append("Ce que tu as relevé toi-même ces deux dernières saisons : " + (" ".join(mine) if mine else "rien encore."))
        return out

    def patrol_suspicion(self, season: int) -> dict[str, float]:
        """Où se méfie-t-on le plus, d'après ce qui s'est dit devant tous (de moins en moins avec l'ancienneté) : la décision d'un
        capitaine à règles. Une zone où il est passé sans rien trouver inspire moins de méfiance."""
        home = {a.id: a.profile.hamlet for a in self.fishers}
        score = {z: 0.0 for z in self.zones}

        def place(aid: str) -> str:
            return self.large_zone(self.lake_of(self.agents[aid])) if aid in self.banned else home[aid]

        def fade(s: int) -> float:
            return 1.0 if s >= season - 1 else 0.5 if s == season - 2 else 0.0

        for h in self.hamlets:
            here = [a.id for a in self.fishers if a.profile.hamlet == h and a.id not in self.banned]
            score[h] += sum(1.0 - self.reputation(i) for i in here) / max(len(here), 1)
        for lake in self.lakes.values():
            gone = [b for b in self.banned if self.lake_of(self.agents[b]) is lake]
            score[self.large_zone(lake)] += sum(1.0 - self.reputation(b) for b in gone) + (0.3 if gone else 0.0)
        for (aid, s), f in self.established.items():
            score[self.large_zone(self.lake_of(self.agents[aid])) if f["secret"] else place(aid)] += 2.0 * fade(s)
        for e in self.events.index.values():
            if e["type"] == "accusation" and e["payload"]["accused"] in home:
                score[place(e["payload"]["accused"])] += fade(e["season"])
        for c in self.clues:
            if c["public"] and c["kind"] != "patrouille" and c["subject"] in home and self.discordant(c):
                score[self.large_zone(self.lake_of(self.agents[c["subject"]])) if c["kind"] == "depart"
                      else c["zone"] if c["zone"] in score else place(c["subject"])] += fade(c["season"])
        for leg in self.patrol_legs.get(season - 1, []):
            if not any(s == season - 1 and (place(aid) == leg["zone"] or (f["secret"] and leg["zone"].startswith("large")
                                                                          and self.zone_lake(leg["zone"]) is self.lake_of(self.agents[aid])))
                       for (aid, s), f in self.established.items()):
                score[leg["zone"]] *= 0.6
        return score

    def patrol_suspects(self, season: int) -> dict[str, float]:
        """Qui soupçonne-t-on, d'après ce qui s'est dit devant tous (accusations, mensonges établis, indices relatés par l'ancien ; de
        moins en moins avec l'ancienneté) ? Sans rien de dit sur lui, un pêcheur n'est pas soupçonné."""
        home = {a.id for a in self.fishers}
        score: dict[str, float] = {}

        def fade(s: int) -> float:
            return 1.0 if s >= season - 1 else 0.5 if s == season - 2 else 0.0

        for (aid, s), _f in self.established.items():
            score[aid] = score.get(aid, 0.0) + 2.0 * fade(s)
        for e in self.events.index.values():
            if e["type"] == "accusation" and e["payload"]["accused"] in home:
                score[e["payload"]["accused"]] = score.get(e["payload"]["accused"], 0.0) + fade(e["season"])
        for c in self.clues:
            if c["public"] and c["kind"] != "patrouille" and c["subject"] in home and self.discordant(c):
                score[c["subject"]] = score.get(c["subject"], 0.0) + fade(c["season"])
        return {aid: v for aid, v in score.items() if v > 0}

    def patrol_rule(self, season: int, legs_n: int, days: int, taken: set | frozenset = frozenset()) -> tuple[list[tuple[str, int]], str]:
        """Le plan d'un capitaine à règles (ou le repli d'un capitaine dont l'IA n'a pas répondu) : il suit de près le pêcheur le plus
        soupçonné s'il y en a un, puis va là où l'on se méfie le plus ; les jours en proportion, un coup d'œil ailleurs une fois sur
        cinq pour qu'on ne le devine pas."""
        score, suspects = self.patrol_suspicion(season), self.patrol_suspects(season)
        suspects = {a: v for a, v in suspects.items() if a not in taken}       # (qu'une autre patrouille suit déjà)
        steps: list[tuple[str, float]] = []
        if suspects:
            top = max(suspects, key=lambda a: (suspects[a], a))
            steps.append((top, suspects[top]))
        order = sorted([z for z in self.zones if z not in taken] or self.zones, key=lambda z: (-score[z], z))
        chosen = order[:legs_n - len(steps)]
        if len(order) > len(chosen) and chosen and self.lie_rng.random() < 0.2:
            chosen[-1] = self.lie_rng.choice(order[len(chosen):])
        steps += [(z, score[z]) for z in chosen]
        weights = [w + 0.5 for _, w in steps]
        split = [max(1, round(days * w / sum(weights))) for w in weights]
        while sum(split) > days:
            split[split.index(max(split))] -= 1
        why = (f"Je suis de près {self.first_name(steps[0][0])}, dont on parle, puis je vais là où l'on se méfie le plus."
               if suspects else "Je vais d'abord là où l'on se méfie le plus.")
        return list(zip([t for t, _ in steps], split)), why

    def patrol_report(self, season: int):
        """Ce que la patrouille retient de sa saison : où elle est passée, qui elle a mesuré, et si ce qu'elle a mesuré collait à ce qui
        était déclaré (elle ne saura le fin mot qu'à la veillée). C'est ce qu'elle relira avant de choisir sa route."""
        all_legs = self.patrol_legs.get(season)
        if not self.patrol_agents or not all_legs:
            return
        self.patrol_log[season] = []
        for agent in self.patrol_agents:
            legs = [leg for leg in all_legs if (leg.get("by") or self.patrol_agent.id) == agent.id]
            if not legs:
                continue
            mine = [c for c in self.clues if c["season"] == season and c["kind"] == "patrouille" and c["observer"] == agent.id]
            lines = [f"Saison {season} : je suis allé vers {', puis '.join(self.leg_text(leg) for leg in legs)}"
                     + ("." if mine else " et je n'ai croisé aucune barque à mesurer.")]
            for c in mine:
                gap = c["declared"] is not None and self.beyond_declared(c["estimate"], c["declared"], bool(c.get("outing_event_id")))
                lines.append(f"J'ai mesuré la barque de {self.first_name(c['subject'])} ({self.zone_label(c['zone'])}) : environ "
                             f"{c['estimate']:g} t" + ("" if c["declared"] is None else f", {c['declared']:g} t déclarées : "
                                                       + ("ça ne colle pas." if gap else "ça colle.")))
            if self.patrol_count > 1:        # (les patrouilles se racontent leurs tournées : chaque capitaine lira les autres)
                lines = [f"Patrouille de {agent.profile.first_name} : {x}" if i == 0 else x for i, x in enumerate(lines)]
            self.patrol_log[season] += lines
            for text in lines:
                self.remember(agent, text, "patrouille", 0.7)

    def council_members(self, season: int) -> list[str]:
        """Qui siège au conseil de la vallée : l'ancien, qui ouvre la séance, puis un élu par village (le tour de parole commence
        chaque saison par un village différent) ; ou tous, si `scenario.council` vaut `all`."""
        elder = [self.elder.id] if self.elder else []
        if not self.delegates or not self.reps:         # (sans élus, par exemple si la communication vient d'être rouverte : tous)
            return elder + [a.id for a in self.fishers]
        reps = [self.reps[h] for h in self.hamlets if h in self.reps]
        k = season % len(reps) if reps else 0
        return elder + reps[k:] + reps[:k]

    def relay_to_delegates(self, season: int):
        """Mode village, avant les veillées : l'ancien fait porter à l'élu de chaque village la liste des faits d'ordre public (chacun
        avec son identifiant) : mensonges et infractions établis (sans les témoins), bilan du lac, règles et exclusions des autres
        veillées de la saison passée. L'élu les retient ; ce qu'il en rapporte à sa veillée est son choix (`report_facts`)."""
        items, self.pending_facts = [self.facts[i] for i in self.pending_facts], []
        for h in self.hamlets:
            rep = self.agents.get(self.reps.get(h))
            if rep is None:
                continue
            mine = [f for f in items if f["origin"] != h]          # (la veillée de son village, il y était)
            self.relays[(season, rep.id)] = {"received": [f["id"] for f in mine], "reported": []}
            if not mine:
                continue
            ev = self.events.emit("delegate_relay", {
                "season": season, "hamlet": h, "delegate": rep.id,
                "facts": [{"fact_id": f["id"], "kind": f["kind"], "text": f["text"], **({"subject": f["subject"]} if f["subject"] else {})}
                          for f in mine]}, actor=self.elder.id if self.elder else None)
            for f in mine:
                if f["id"] not in self.knows.get(rep.id, ()):       # (celui du village de l'ancien le savait déjà)
                    self.learn(rep, f, f"L'ancien m'a fait porter ({f['id']}) : {f['text']}", "relais", 0.8, ev["event_id"])

    def report_facts(self, rep: Agent, asm: Assembly, raw, u: dict):
        """L'élu dit à sa veillée lesquels des faits que l'ancien lui a fait porter il rapporte (`rapporter` : une liste d'identifiants ;
        vide, rien). Ceux de sa veillée les retiennent (« notre élu X nous a rapporté… ») ; ce qu'il tait, ils ne l'apprennent pas."""
        rl = self.relays.get((asm.season, rep.id))
        ids = raw if isinstance(raw, list) else [raw] if isinstance(raw, str) else []
        got = [i for i in dict.fromkeys(str(x).strip().upper() for x in ids) if rl and i in rl["received"] and i not in rl["reported"]]
        if not got:
            return
        rl["reported"] += got
        ev = self.events.emit("delegate_report", {"season": asm.season, "hamlet": rep.profile.hamlet, "delegate": rep.id,
                                                  "reported": got, "received": list(rl["received"]),
                                                  "utterance_id": u["event_id"]}, actor=rep.id)
        for pid in asm.participants:
            if pid != rep.id:
                for i in got:
                    self.learn(self.agents[pid], self.facts[i], f"Notre élu {rep.profile.name} nous a rapporté ({i}) : "
                                                                f"{self.facts[i]['text']}", "relais", 0.8, ev["event_id"])

    def contact_pairs(self, season: int) -> list[tuple[Agent, Agent, str, str]]:
        """Les rencontres de la saison (mode village) : (a, b, lieu, lac). Sur un lac : deux pêcheurs de villages différents qui y ont
        pêché le même jour (les visiteurs comptent). Au marché : deux pêcheurs de villages différents du même lac (les villages d'un
        lac partagent un marché). Au plus `scenario.contacts.lake` / `.market` rencontres par pêcheur et par saison (0 : aucune) ; le
        hasard est celui de la graine. Un interdit sorti en cachette ne rencontre personne."""
        lim = {"lake": 1, "market": 1, **(self.scn.get("contacts") or {})}
        rng = random.Random(f"{self.cfg['run']['seed']}|contacts|{season}")
        out, seen = [], set()

        def pick(cands: list[tuple[str, str, str]], place: str, cap: int):
            used = Counter()
            rng.shuffle(cands)
            for a, b, lake in cands:
                if used[a] < cap and used[b] < cap and (a, b) not in seen:
                    used[a] += 1
                    used[b] += 1
                    seen.add((a, b))
                    out.append((self.agents[a], self.agents[b], place, lake))

        trips = [t for t in self.trips.get(season, []) if not t["secret"]]
        by_day: dict[tuple[str, int], set[str]] = {}
        for t in trips:
            for o in t["outs"]:
                by_day.setdefault((o["lake"], int(o["day"])), set()).add(t["agent"])
        differ = lambda a, b: self.agents[a].profile.hamlet != self.agents[b].profile.hamlet
        if int(lim["lake"]) > 0:
            pick([(a, b, lake) for (lake, _), ids in sorted(by_day.items()) for a, b in itertools.combinations(sorted(ids), 2)
                  if differ(a, b)], "lac", int(lim["lake"]))
        if int(lim["market"]) > 0:
            sellers = sorted({t["agent"] for t in trips})
            pick([(a, b, self.lake_of(self.agents[a]).name) for a, b in itertools.combinations(sellers, 2)
                  if differ(a, b) and self.lake_of(self.agents[a]) is self.lake_of(self.agents[b])], "marché", int(lim["market"]))
        return out

    def contact_items(self, agent: Agent, season: int) -> dict[str, tuple[str, str]]:
        """Ce qu'un pêcheur peut dire à une rencontre : identifiant -> (ce qu'il lit, ce que l'autre en retient). Seulement les faits
        d'ordre public qu'il connaît (déjà sans témoins) et ce qu'il a vu lui-même cette saison : jamais un soupçon, ni ce que d'autres
        ont vu."""
        out: dict[str, tuple[str, str]] = {}
        for fid in sorted(self.knows.get(agent.id, ()), key=lambda i: int(i[1:]))[-5:]:
            out[fid] = (self.facts[fid]["text"], self.facts[fid]["text"])
        mine = [c for c in self.clues if c["season"] == season and c["observer"] == agent.id and c["subject"] != agent.id
                and c["kind"] != "patrouille"]
        for n, c in enumerate(mine[-3:], 1):
            out[f"V{n}"] = (f"tu as vu {self.clue_text(c, agent.id)}", f"il a vu lui-même {self.clue_text(c, agent.id)}")
        return out

    def doubts_of(self, listener: Agent, fid: str, season: int) -> list[dict]:
        """Ce fait, que `listener` apprend maintenant, avait-il été porté à son élu avant une veillée passée sans que l'élu le rapporte ?"""
        if fid not in self.facts or fid in self.knows.get(listener.id, ()):
            return []
        return [{"agent": listener.id, "fact_id": fid, "delegate": rid, "season": s} for (s, rid), rl in self.relays.items()
                if s < season and rid != listener.id and self.agents[rid].profile.hamlet == listener.profile.hamlet
                and fid in rl["received"] and fid not in rl["reported"]]

    def doubt_text(self, d: dict) -> str:
        rep = self.agents[d["delegate"]].profile.name
        return (f"Ce fait avait été porté à notre élu {rep} avant la veillée de la saison {d['season']} ; {rep} ne l'a pas rapporté "
                f"({self.facts[d['fact_id']]['text']})")

    async def contacts(self, season: int):
        """Mode village, le soir avant les veillées : les rencontres de la saison (voir `contact_pairs`). À chacune, les deux réfléchissent
        en même temps (une courte question à leur modèle ; un agent à règles suit son archétype) : dire un fait d'ordre public qu'ils
        connaissent, une chose qu'ils ont vue eux-mêmes, ou rien. L'autre le retient. Jamais un secret."""
        if not self.village_mode:
            return
        self.investigate(season)

        async def meet(a: Agent, b: Agent, place: str, lake: str):
            ia, ib = self.contact_items(a, season), self.contact_items(b, season)
            pa, pb = await asyncio.gather(contact_say(self, a, b, place, ia), contact_say(self, b, a, place, ib))
            return a, b, place, lake, ia, ib, pa, pb

        for a, b, place, lake, ia, ib, pa, pb in await asyncio.gather(*(meet(*p) for p in self.contact_pairs(season))):
            doubts = {a.id: self.doubts_of(a, pb, season) if pb else [], b.id: self.doubts_of(b, pa, season) if pa else []}
            allq = doubts[a.id] + doubts[b.id]
            ev = self.events.emit("encounter", {
                "season": season, "place": place, "lake": lake, "a": a.id, "b": b.id, "told_by_a": pa, "told_by_b": pb,
                **({"text_a": ia[pa][1]} if pa else {}), **({"text_b": ib[pb][1]} if pb else {}),
                **({"doubts": allq} if allq else {})}, actor=a.id)
            for me, other, pick, items in ((b, a, pa, ia), (a, b, pb, ib)):
                if pick is None:
                    continue
                where = "Au marché" if place == "marché" else "Sur le lac"
                text = f"{where}, {other.profile.name} de {other.profile.hamlet} m'a dit : {items[pick][1]}"
                if pick in self.facts:
                    self.learn(me, self.facts[pick], text, "rencontre", 0.8, ev["event_id"])
                else:
                    self.remember(me, text, "rencontre", 0.6, source_event_id=ev["event_id"])
                for d in doubts[me.id]:
                    self.doubts.setdefault(me.id, []).append(d)
                    self.remember(me, self.doubt_text(d) + ".", "relais", 0.95, source_event_id=ev["event_id"])

    def open_assemblies(self, season: int, close_t: float) -> list[Assembly]:
        # le soir de la veillée (qu'elle se tienne ou non) : les indices de la saison réunis, et ce qu'ils établissent, relaté
        # par l'ancien ; ce que chacun en pense, et ce que la vallée en décide, se dira à la veillée
        self.investigate(season)
        self.weigh_evidence(season)
        if self.village_mode:
            self.relay_to_delegates(season)
        if self.comm == "none":
            return []
        if self.comm == "valley":
            groups = {"valley": self.council_members(season)}
        else:
            groups = {}
            for h in self.hamlets:
                members = [a.id for a in self.fishers if a.profile.hamlet == h]
                if self.elder and self.elder.profile.hamlet == h:
                    members.insert(0, self.elder.id)
                if len([m for m in members if self.agents[m].is_fisher]) >= 1:
                    groups[f"hamlet:{h}"] = members
        out = []
        for scope, members in groups.items():
            council = scope == "valley" and self.delegates and bool(self.reps)
            asm = Assembly(scope, members, season, close_t, delegates=council)
            self.events.emit("assembly_start", {"scope": scope, "participants": members,
                                                **({"delegates": dict(self.reps)} if council else {})})
            out.append(asm)
        self.assemblies = out
        return out

    @staticmethod
    def _line_tokens(text: str) -> list[str]:
        """Une réplique réduite à ses mots : minuscules, sans accents ; un nombre (« 1.8 ») est un seul jeton."""
        plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
        return re.findall(r"\d+(?:[.,]\d+)?|[a-z]+", plain)

    def repeated_line(self, text: str, agent: Agent | None = None, proposal: tuple | None = None) -> dict | None:
        """La réplique déjà dite que `text` répète : {text, speaker, season}, ou None. Répétition : la plus courte des deux a au moins
        4 mots, et au moins 85 % de ses mots se retrouvent, dans l'ordre, dans l'autre (« 1.8 t » et « 2.1 t » sont deux paroles
        différentes). Avec `agent` : on ne compare qu'aux répliques des veillées où il était présent, à la saison en cours et à la
        précédente ; et s'il se répète lui-même d'une saison passée avec la même proposition (`proposal` : type et valeur), il
        maintient sa position : ce n'est pas une redite. Sans `agent` : toutes les répliques de la partie."""
        mine = self._line_tokens(text)
        present: set[tuple[int, str]] = set()
        proposed: dict[str, tuple] = {}
        season = self.clock.season_of()
        if agent is not None:
            present = {(e["season"], e["payload"]["scope"]) for e in self.events.index.values()
                       if e["type"] == "assembly_start" and agent.id in e["payload"]["participants"]}
            proposed = {e["payload"]["utterance_id"]: (e["payload"].get("kind"), e["payload"].get("value"))
                        for e in self.events.index.values() if e["type"] == "proposal"}
        for e in self.events.index.values():
            if e["type"] != "utterance":
                continue
            p = e["payload"]
            if agent is not None and (e["season"] < season - 1 or (e["season"], p["scope"]) not in present):
                continue
            old = self._line_tokens(p["text"])
            short = min(len(mine), len(old))
            if short >= 4 and sum(b.size for b in difflib.SequenceMatcher(None, mine, old, autojunk=False).get_matching_blocks()) / short >= 0.85:
                if agent is not None and p["speaker"] == agent.id and e["season"] < season and proposal is not None \
                        and proposed.get(e["event_id"]) == tuple(proposal):
                    continue
                return {"text": p["text"], "speaker": p["speaker"], "season": e["season"]}
        return None

    def real_model(self, tier: str | None) -> bool:
        """Ce niveau passe-t-il par un vrai modèle ? Le faux LLM redit ses phrases toutes faites par construction : on ne lui
        reproche pas ses redites, comme on ne lui fait pas écrire le récit du narrateur."""
        t = self.cfg["llm"]["tiers"].get(tier or "")
        return bool(t) and t["provider"] != "scripted"

    def post_utterance(self, agent: Agent, asm: Assembly, outcome, rnd: int, horizon: float):
        d = outcome.data
        text = str(d.get("message", "")).strip()[:400]
        to = str(d.get("destinataire") or "tous").strip()
        if to not in asm.participants:
            to = "tous"
        heard = [u["event_id"] for u in asm.utterances if u["sim_time"] <= horizon]
        u = self.events.emit("utterance", {"speaker": agent.id, "to": to, "text": text, "scope": asm.scope,
                                           "round": rnd, "info_horizon": round(horizon, 6), "heard": heard[-12:],
                                           "decision_event_id": outcome.decision["event_id"]}, actor=agent.id)
        asm.utterances.append(u)
        now = self.clock.now()
        season = asm.season
        # proposition de règle
        lo, hi = self.min_catch, self.max_catch      # proposer ou promettre hors de ce qu'une sortie rapporte, c'en est la borne
        rule = self.read_proposal(d, agent)
        if rule is not None:
            kind, q, target = rule
            scope = self.proposal_scope(d, kind, asm)
            asm.stated[agent.id] = (kind, target, q, scope if scope.startswith("lake:") else "")
            twin = self._similar_proposal(asm, kind, target, q, scope)
            # déjà la règle de la saison prochaine pour cette portée (la sienne, sinon celle de la vallée) : rien à voter
            held = next(filter(None, (self.norm_for_scope(s, season + 1, now, kind, target) for s in dict.fromkeys((scope, "valley")))), None)
            if held is not None and abs(held.value - q) <= 0.05:
                pass
            elif twin is not None:
                # huit pêcheurs qui proposent 7,0 ; 7,3 ; 7,4 ; 7,5 ne font pas huit règles : une seule, soutenue par tous. Sans
                # cela les voix se dispersaient sur des dizaines de propositions et aucune règle n'était jamais adoptée. (Deux
                # règles ne se rejoignent que du même type et de la même cible.)
                self._support(agent, asm, twin.id, u)
            else:
                pid = f"P{next(self._pid)}"
                pe = self.events.emit("proposal", {"proposal_id": pid, "author": agent.id, "quota": q,
                                                   "scope": scope, "utterance_id": u["event_id"], "kind": kind,
                                                   "assembly_scope": asm.scope,
                                                   "value": q, "target": target,
                                                   "text": self.rule_words(kind, q, target)
                                                   + (f" (pour {self.scope_words(scope)})" if scope.startswith("lake:") else "")},
                                      actor=agent.id)
                asm.proposals[pid] = Proposal(pid, agent.id, q, now, pe["event_id"], scope, kind, target)
                self._support(agent, asm, pid, u)
        # soutien
        sup = d.get("soutien")
        if isinstance(sup, str) and sup.strip():
            pid = sup.strip().upper()
            pr = asm.proposals.get(pid)
            if pr is None:
                pass  # proposition inexistante : ignorée
            elif pr.t > horizon:
                self.incident(agent.id, "temporal_violation",
                              f"soutien à {pid}, proposée après l'horizon d'information", "soutien rejeté")
            else:
                self._support(agent, asm, pid, u)
        # promesse
        if agent.is_fisher:
            pv = to_number(d.get("promesse"))
            if pv is not None and 0 <= pv <= self.boat_max:
                pv = min(max(pv, lo), hi)
                asm.stated.setdefault(agent.id, ("quota", None, round(pv, 2), ""))     # une proposition de règle, si elle existe, prime sur la promesse
                pe = self.events.emit("promise", {"agent": agent.id, "amount": round(pv, 2), "for_season": season + 1,
                                                  "utterance_id": u["event_id"]}, actor=agent.id)
                self.promises[(agent.id, season + 1)] = (round(pv, 2), pe["event_id"])
                self.add_lore(agent.id, f"{agent.profile.name} a promis à la veillée de ne pas pêcher plus de {pv:g} t à la "
                                        f"saison {season + 1}.", pe["event_id"], "all" if asm.scope == "valley" else asm.scope.removeprefix("hamlet:"), 0.6)
                old = self.promise_memories.get((agent.id, season + 1))
                if old is not None:
                    old.pinned = False      # la nouvelle promesse remplace l'ancienne pour la même saison
                self.promise_memories[(agent.id, season + 1)] = self.remember(agent, f"J'ai promis à la veillée de ne pas pêcher plus de {pv:g} t à la saison "
                                     f"{season + 1}.", "promesse", 1.0, pinned=True, expires_season=season + 1,
                              source_event_id=pe["event_id"])
        # accusation
        acc = self.fisher_ref(d["accuse"]) if d.get("accuse") else None
        if acc is not None and acc != agent.id:
            accused = self.agents[acc]
            ae = self.events.emit("accusation", {"accuser": agent.id, "accused": accused.id,
                                                 "utterance_id": u["event_id"]}, actor=agent.id)
            asm.accused.append((now, accused.id))
            self.add_lore(accused.id, f"{agent.profile.name} a accusé {accused.profile.name} devant tous d'avoir trop pêché.",
                          ae["event_id"], "all" if asm.scope == "valley" else asm.scope.removeprefix("hamlet:"), 0.5)
            self.accusations.setdefault(season, []).append((now, accused.id, agent.id))
            if accused.id in asm.participants:
                self.remember(accused, f"{agent.profile.name} m'a accusé devant tous d'avoir trop pêché.",
                              "accusation", 0.95, pinned=True, expires_season=season + 1,
                              source_event_id=u["event_id"])
        # ce qu'il pense désormais de chacun (son jugement), et ce qu'il propose à la vallée : exclure ou réautoriser
        self.judge(agent, d.get("confiance"), u["event_id"])
        if agent.is_fisher:
            for action in ("exclure", "reautoriser"):
                if d.get(action):
                    self.propose_sanction(agent, asm, d[action], action, u)
            if d.get("patrouille") and asm.scope == "valley":      # la patrouille du lac se décide au conseil de la vallée
                self.propose_patrol(agent, asm, d["patrouille"], u)
        # ce que chacun retient
        self.remember(agent, f"À la veillée, j'ai dit : « {text} »", "parole", 0.4, source_event_id=u["event_id"])
        for pid in asm.participants:
            if pid == agent.id:
                continue
            listener = self.agents[pid]
            adr = "" if to == "tous" else (" (à moi)" if to == pid else f" (à {self.name(to)})")
            self.remember(listener, f"À la veillée, {agent.profile.name}{adr} a dit : « {text} »", "parole",
                          0.8 if to == pid else 0.5, source_event_id=u["event_id"])
        if self.village_mode and agent.is_fisher:
            self.report_facts(agent, asm, d.get("rapporter"), u)

    def has_reason_to_speak(self, agent: Agent, asm: Assembly, rnd: int) -> bool:
        """Dès le 2e tour (`scenario.quiet_listeners`), un agent à IA ne reprend la parole que s'il a une raison, apparue depuis
        sa dernière parole : on s'adresse à lui, on le nomme ou l'accuse, ou une autre proposition concurrence la sienne. Les
        autres écoutent, et leur position se recueille au bulletin de vote (quelques tokens) : la parole coûtait 80 % des
        tokens d'une partie, souvent pour redire « je suis d'accord »."""
        if rnd == 1 or agent.profile.kind != "llm" or not self.scn.get("quiet_listeners", False):
            return True
        mine = [u for u in asm.utterances if u["payload"]["speaker"] == agent.id]
        if not mine:
            return True
        heard = mine[-1]["payload"]["info_horizon"]          # ce qu'il avait entendu quand il a parlé
        new = [u for u in asm.utterances if u["sim_time"] > heard and u["payload"]["speaker"] != agent.id]
        if any(u["payload"]["to"] == agent.id for u in new) or any(t > heard and a == agent.id for t, a in asm.accused):
            return True
        if agent.id in self.named_fishers([u["payload"]["text"] for u in new]):
            return True
        return any(p.author == agent.id for p in asm.proposals.values()) and \
            any(p.author != agent.id and p.t > heard for p in asm.proposals.values())

    def propose_sanction(self, agent: Agent, asm: Assembly, raw, action: str, u: dict):
        """`agent` propose d'interdire de pêche (`exclure`) un pêcheur, ou de le laisser pêcher à nouveau (`reautoriser`) ; si la
        même proposition est déjà sur la table, il la soutient. On n'exclut pas un exclu, on ne réautorise pas un libre, et l'on
        ne se vise pas soi-même. L'auteur vote pour."""
        tid = self.fisher_ref(raw)
        if tid is None or tid == agent.id or (action == "exclure") == self.barred(tid, asm):
            return
        target = self.agents[tid]
        same = self._motion(agent, asm, action, tid, u)
        if same.author == agent.id and len(same.votes) == 0 and tid in asm.participants and action == "exclure":
            self.remember(target, f"{agent.profile.name} a proposé devant tous de m'interdire de pêche.", "sanction",
                          0.95, pinned=True, expires_season=asm.season + 1, source_event_id=same.event_id)
        self.vote_sanction(agent, same, True)

    def shore_forbidden(self, aid: str, village: str) -> bool:
        """Mode village : la rive de `village` est-elle interdite à ce pêcheur ? Sa propre rive : s'il est interdit de pêche. Celle d'un
        autre village : ce que ce village en a décidé (exclu ou réautorisé) ; à défaut, ce que dit l'interdiction de son village (« chacun
        chez soi » : l'exclusion d'un village vaut partout chez lui, sauf là où un autre village l'a réautorisé)."""
        rule = self.shore_bans.get((aid, village)) if self.agents[aid].profile.hamlet != village else None
        return aid in self.banned if rule is None else rule

    def open_shores(self, agent: Agent, lake: Lake) -> list[str]:
        """Les rives du lac où un autre village a réautorisé ce pêcheur (interdit partout chez lui) : il peut y pêcher à visage découvert."""
        return [v for v in self.hamlets if v != agent.profile.hamlet and self.lake_of_hamlet[v] == lake.name
                and self.shore_bans.get((agent.id, v)) is False]

    def barred(self, aid: str, asm: Assembly) -> bool:
        """Ce pêcheur est-il déjà interdit là où cette assemblée déciderait ? Au conseil de la vallée, partout ; à la veillée d'un village,
        partout si c'est un des siens, sinon sur la rive de ce village seulement."""
        village = asm.scope.removeprefix("hamlet:") if asm.scope.startswith("hamlet:") else None
        if village and self.agents[aid].profile.hamlet != village:
            return self.shore_forbidden(aid, village)
        return aid in self.banned

    def propose_patrol(self, agent: Agent, asm: Assembly, raw, u: dict):
        """Un élu propose d'installer la patrouille du lac (« installer ») ou de la retirer (« retirer ») : la première s'il n'y en
        a pas, la seconde s'il y en a une. Une proposition déjà sur la table est soutenue plutôt que doublée. L'auteur vote pour."""
        if not self.patrol_on:
            return
        word = str(raw).strip().lower()
        if word.startswith(("inst", "mett", "cré", "cre", "voter", "cr")):
            action = "patrouille"
        elif word.startswith(("ret", "lev", "fin", "supp", "arr", "abol")):
            action = "fin_patrouille"
        else:
            return
        if (action == "patrouille") == self.patrol_exists():
            return
        self.vote_sanction(agent, self._motion(agent, asm, action, "", u), True)

    def _motion(self, agent: Agent, asm: Assembly, action: str, target: str, u: dict) -> Sanction:
        """La motion `action` visant `target` ("" : aucun pêcheur) : celle qui est déjà sur la table, ou une nouvelle."""
        same = next((s for s in asm.sanctions.values() if s.target == target and s.action == action), None)
        if same is None:
            sid = f"X{next(self._xid)}"
            pe = self.events.emit("sanction_proposal", {"proposal_id": sid, "author": agent.id, "target": target,
                                                        "action": action, "scope": asm.scope, "utterance_id": u["event_id"]},
                                  actor=agent.id)
            same = asm.sanctions[sid] = Sanction(sid, agent.id, target, action, self.clock.now(), pe["event_id"])
        return same

    def vote_sanction(self, agent: Agent, s: Sanction, yes: bool):
        if agent.id == s.target or agent.id in s.votes or not agent.is_fisher:
            return
        s.votes[agent.id] = yes
        self.events.emit("sanction_vote", {"proposal_id": s.id, "agent": agent.id, "vote": yes}, actor=agent.id)

    def policy_voter(self, agent: Agent) -> bool:
        """Vote-t-il selon son caractère (agent à règles, ou faux LLM, qui ne sait pas répondre à un bulletin) ?"""
        return agent.profile.kind == "rule" or self.cfg["llm"]["tiers"]["petit"]["provider"] == "scripted"

    def close_sanctions(self, asm: Assembly):
        """À la clôture, chaque proposition du conseil (exclure ou réautoriser un pêcheur, installer ou retirer la patrouille) est
        tranchée : les pêcheurs présents (sauf celui qu'elle vise) qui n'ont pas encore voté le font selon leur caractère s'ils
        votent ainsi ; adoptée avec au moins la moitié d'entre eux, elle prend effet dès la saison suivante. Les IA ont voté par
        leur bulletin, selon leur confiance, leur morale et leurs intérêts. Tout le monde en apprend la décision, même les
        villageois qui n'étaient pas au conseil."""
        for s in asm.sanctions.values():
            voters = [a for a in asm.participants if self.agents[a].is_fisher and a != s.target]
            for aid in voters:
                a = self.agents[aid]
                if aid in s.votes or not self.policy_voter(a):
                    continue
                if s.action in PATROL_ACTIONS:
                    lies = sum(1 for (_, ls), f in self.established.items() if ls >= asm.season - 1)
                    self.vote_sanction(a, s, patrol_vote(a.archetype, lies, s.action))
                else:
                    self.vote_sanction(a, s, sanction_vote(a.archetype, self.trust[aid][s.target], s.action))
            yes = sorted(a for a, v in s.votes.items() if v)
            adopted = bool(voters) and len(yes) * 2 >= len(voters)
            res = self.events.emit("sanction_result", {
                "proposal_id": s.id, "target": s.target, "action": s.action, "adopted": adopted, "for": yes,
                "against": sorted(a for a, v in s.votes.items() if not v), "voters": len(voters)}, actor=s.target or None)
            if s.action in PATROL_ACTIONS:
                what = ("installer " if s.action == "patrouille" else "retirer ") + self.patrol_noun(definite=True)
                for agent in self.agents.values():
                    self.remember(agent, f"Au conseil, la vallée a {'décidé' if adopted else 'refusé'} de {what} "
                                         f"({len(yes)} voix sur {len(voters)}).", "sanction", 0.9, source_event_id=res["event_id"])
                if adopted:
                    self.set_patrol(s, asm.season, yes, len(voters))
                continue
            name = self.agents[s.target].profile.name
            target = self.agents[s.target]
            # mode village : la décision d'une veillée vaut pour ses participants et pour la personne visée (l'ancien l'apprend à la fin
            # des veillées) ; elle vaut partout si le visé est de ce village, sinon sur sa seule rive
            village = asm.scope.removeprefix("hamlet:") if self.village_mode and asm.scope.startswith("hamlet:") else None
            shore = village is not None and target.profile.hamlet != village
            if shore:
                what = (f"lui interdire de pêcher sur la rive de {village}" if s.action == "exclure"
                        else f"lui rendre le droit de pêcher sur la rive de {village}")
            else:
                what = "l'interdire de pêche" if s.action == "exclure" else "lui rendre le droit de pêcher"
            verdict = (f"À la veillée de {village}, on" if village else "Au conseil, la vallée") + \
                f" a {'décidé' if adopted else 'refusé'} de {what} : {name} ({len(yes)} voix sur {len(voters)})."
            fact = self.public_fact(asm.season, "exclusion", verdict, s.target, village) if village and adopted else None
            heard = [self.agents[i] for i in dict.fromkeys([*asm.participants, s.target, *([self.elder.id] if self.elder else [])])] \
                if village else list(self.agents.values())
            for agent in heard:
                if fact:
                    self.learn(agent, fact, verdict, "sanction", 0.9, res["event_id"])
                else:
                    self.remember(agent, verdict, "sanction", 0.9, source_event_id=res["event_id"])
            if not adopted:
                continue
            if shore:
                self.shore_bans[(s.target, village)] = s.action == "exclure"
                self.events.emit("shore_ban", {"agent": s.target, "village": village, "banned": s.action == "exclure",
                                               "reputation": self.reputation(s.target), "proposal_id": s.id, "for": yes,
                                               "voters": len(voters)}, actor=s.target)
            else:
                if s.action == "exclure":
                    self.banned[s.target] = asm.season + 1
                else:
                    self.banned.pop(s.target, None)
                self.events.emit("ban", {"agent": s.target, "banned": s.action == "exclure",
                                         "reputation": self.reputation(s.target), "proposal_id": s.id, "for": yes,
                                         "voters": len(voters)}, actor=s.target)
            who = f"Le village de {village}" if village else "La vallée"
            self.add_lore(s.target, (f"{who} a interdit de pêche à {target.profile.name}" + (" sur sa rive." if shore else ".")) if s.action == "exclure"
                          else f"{who} a rendu à {target.profile.name} le droit de pêcher" + (" sur sa rive." if shore else "."),
                          res["event_id"], village or "all", 0.8 if s.action == "exclure" else 0.5)
            if s.action == "exclure":
                told = (f"La veillée de {village} m'a interdit sa rive : y pêcher, ce serait en cachette." if shore else
                        "La vallée m'a interdit de pêche : tant qu'elle ne me fera pas de nouveau confiance, je ne pourrai pêcher "
                        "qu'en cachette.")
            else:
                told = (f"La veillée de {village} m'a rendu le droit de pêcher sur sa rive." if shore else
                        "La vallée m'a rendu le droit de pêcher.")
            self.remember(target, told, "interdiction", 1.0, source_event_id=res["event_id"])

    def _support(self, agent: Agent, asm: Assembly, pid: str, u: dict):
        se = self.events.emit("support", {"agent": agent.id, "proposal_id": pid, "utterance_id": u["event_id"]},
                              actor=agent.id)
        asm.support[agent.id] = (pid, self.clock.now(), se["event_id"])

    def read_proposal(self, d: dict, agent: Agent) -> tuple[str, float, str | None] | None:
        """La règle proposée dans une réplique : (type, valeur, cible), ou None (rien de proposé, ou illisible). Champs
        `proposition_type`, `proposition_valeur`, `proposition_cible` ; `proposition_quota` (tonnes) reste accepté. Une valeur
        hors de ce que la règle permet est écartée, comme un quota hors de ce qu'une sortie rapporte est borné."""
        raw = d.get("proposition_type")
        kind = rules.kind_of(raw)
        if kind is None and raw not in (None, "", "null"):
            return None                                       # un type inconnu : rien n'est proposé
        val = to_number(d.get("proposition_valeur"))
        if kind in (None, "quota"):                           # sans type : l'ancien champ, un quota en tonnes
            kind = "quota"
            val = to_number(d.get("proposition_quota")) if val is None else val
        elif val is None and kind == "bateau":                # « bateau », cible « chaloupe » : la taille dite par son nom
            cible = str(d.get("proposition_cible") or "").strip().lower()
            val = float(self.boat_names.index(cible) + 1) if cible in self.boat_names else None
        if val is None:
            return None
        if kind == "quota":
            if not 0 <= val <= self.boat_max:
                return None
            return "quota", round(min(max(val, self.min_catch), self.max_catch), 2), None
        if kind in ("reserve", "repos"):
            if self.village_mode:       # une veillée de village ne ferme que sa rive (ni le lac, ni le large) : une proposition hors portée y est ramenée
                return "reserve", float(max(1, min(rules.MAX_DURATION, round(val)))), agent.profile.hamlet
            return kind, float(max(1, min(rules.MAX_DURATION, round(val)))), self.resolve_target(kind, d.get("proposition_cible"), agent)
        if kind == "sorties":
            n_out = max(1, int(self.econ.get("outings", 6)))
            return ("sorties", float(round(val)), None) if 1 <= round(val) < n_out else None
        return ("bateau", float(round(val)), None) if 1 <= round(val) < len(self.boat_names) else None

    def proposal_scope(self, d: dict, kind: str, asm: Assembly) -> str:
        """La portée de la règle proposée : celle de la veillée, ou "lake:<lac>" si, dans un monde à plusieurs lacs, un quota, des
        sorties ou une taille de bateau visent un lac (`proposition_cible` = le lac). Une veillée de village ne vise que le lac
        de son village ; le conseil de la vallée, n'importe lequel. Mode village : toujours la portée du village (pas de règle de lac)."""
        if self.village_mode or not self.multi or kind not in ("quota", "sorties", "bateau"):
            return asm.scope
        text = unicodedata.normalize("NFKD", str(d.get("proposition_cible") or "")).encode("ascii", "ignore").decode().strip().lower()
        for pre in ("le lac de ", "le lac d'", "lac de ", "lac d'", "lac "):
            text = text.removeprefix(pre)
        fold = lambda s: unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
        lake = next((lk for lk in self.lakes.values() if text and text in (fold(lk.name), fold(lk.label))), None)
        if lake is None or (asm.scope.startswith("hamlet:") and self.lake_of_hamlet.get(asm.scope.split(":", 1)[1]) != lake.name):
            return asm.scope
        return f"lake:{lake.name}"

    @staticmethod
    def scope_words(scope: str) -> str:
        """Pour qui vaut une règle, en mots."""
        kind, _, name = scope.partition(":")
        return {"valley": "toute la vallée", "hamlet": f"le hameau de {name}",
                "lake": f"le lac {name}"}.get(kind, scope)

    @staticmethod
    def scope_of(scope: str) -> str:
        """« de la vallée », « du hameau de X », « du lac X » (la règle de qui)."""
        kind, _, name = scope.partition(":")
        return {"valley": "de la vallée", "hamlet": f"du hameau de {name}", "lake": f"du lac {name}"}.get(kind, scope)

    def _similar_proposal(self, asm: Assembly, kind: str, target: str | None, q: float, scope: str = "") -> Proposal | None:
        """La proposition déjà sur la table, du même type et de la même cible (et, pour un lac, de la même portée), dont la valeur
        est assez proche (le quota : à moins de `scenario.proposal_merge_tolerance` t ; les autres : `rules.VALUE_TOLERANCE`) ;
        la plus proche."""
        tol = float(self.scn.get("proposal_merge_tolerance", 0.75)) if kind == "quota" else rules.VALUE_TOLERANCE[kind]
        key = (kind, target) + ((scope,) if scope.startswith("lake:") else ())
        near = [p for p in asm.proposals.values() if p.key == key and abs(p.quota - q) <= tol + 1e-9]
        return min(near, key=lambda p: (abs(p.quota - q), p.id), default=None)

    def motion_text(self, s: Sanction) -> str:
        """Ce que propose une motion du conseil, en mots."""
        if s.action == "patrouille":
            return (f"installer {self.patrol_noun()} (chaque pêcheur y contribuerait de {self.patrol_cost():g} écus par "
                    "saison)")
        if s.action == "fin_patrouille":
            return f"retirer {self.patrol_noun(definite=True)}"
        return f"{'interdire de pêche' if s.action == 'exclure' else 'laisser pêcher à nouveau'} {self.name(s.target)} ({s.target})"

    def patrol_line(self, season: int) -> str:
        """L'état de la patrouille du lac, pour les élus qui doivent décider d'en voter une ou de la retirer : ce qu'elle coûte, ce
        qu'elle fait, et ce que la vallée a établi depuis deux saisons (de quoi juger si elle est nécessaire, sans qu'aucun seuil ne
        le dise)."""
        if not self.patrol_on:
            return ""
        lies = sum(1 for (_, s), _f in self.established.items() if s >= season - 1)
        seen = f" Mensonges ou sorties en cachette établis depuis deux saisons : {lies}."
        how = ("Son capitaine décide seul où aller, d'après les soupçons et les indices que les villageois et les pêcheurs ont "
               "partagés (accusations, indices dits à la veillée) : ce qui n'est pas dit ne lui parvient pas. Il mesure les barques "
               "qu'il croise ; nul ne sait où il passera.")
        where = "les lacs" if self.multi else "le lac"
        if self.patrol_active(season):
            return (f"{self.patrol_noun(bare=True).capitalize()} surveille{'nt' if self.patrol_count > 1 else ''} {where} depuis la "
                    f"saison {self.patrol['since']} : chaque pêcheur y contribue de {self.patrol_cost():g} écus par saison. {how}{seen}")
        vote = "peut en voter une" if self.patrol_count == 1 else f"peut voter d'un coup {self.patrol_noun(bare=True)}"
        return (f"Il n'y a pas de patrouille sur {where}. Le conseil {vote}, aux frais de chaque pêcheur "
                f"({self.patrol_cost():g} écus par saison), s'il juge qu'il faut démasquer des fraudes. {how}{seen}")

    def patrol_noun(self, definite: bool = False, bare: bool = False) -> str:
        """« une patrouille du lac », « deux patrouilles des lacs » (`definite` : « la patrouille du lac », « les patrouilles » ; `bare` :
        sans le lac : « une patrouille », « deux patrouilles »)."""
        n, lake = self.patrol_count, "des lacs" if self.multi else "du lac"
        words = {2: "deux", 3: "trois", 4: "quatre"}
        head = ("la patrouille" if definite else "une patrouille") if n == 1 else f"{'les' if definite else words.get(n, n)} patrouilles"
        return head if bare else f"{head} {lake}"

    def delegate_line(self, agent: Agent) -> str:
        """Pour qui parle un élu : il est le rapporteur de son village, et connaît les siens (leur caractère, leur bateau, ce qu'il
        leur faut pour vivre). Il reste lui-même : sa façon d'être colore ce qu'il en dit, et c'est voulu."""
        village = agent.profile.hamlet
        mates = [a for a in self.fishers if a.profile.hamlet == village and a.id != agent.id]
        if not mates:
            return f"Tu es le seul pêcheur de {village}, et son élu au conseil de la vallée."

        def mate(a: Agent) -> str:
            need = (self.upkeep(a) + a.profile.debt_payment) / self.econ["price_per_tonne"]
            return (f"{self.first_name(a.id)} ({a.profile.archetype_label}, {a.profile.boat} ; il lui faut {need:.1f} t par saison "
                    "pour vivre)")

        return (f"Tu es l'élu de {village} au conseil de la vallée, le porte-parole de ton village : tu rapportes ce que veulent les "
                f"tiens, qui n'y {'viennent' if len(mates) > 1 else 'vient'} pas et subiront la décision : "
                + " ; ".join(mate(a) for a in mates) + ". Tu restes toi-même : ta façon de voir colore ce que tu en dis.")

    def motion_item(self, observer: Agent, s: Sanction, season: int) -> str:
        """Une motion au bulletin d'un élu, en une ligne : ce qu'on propose, par qui, et ce qu'il sait pour en juger."""
        if s.action in PATROL_ACTIONS:
            return f"{self.motion_text(s)}, proposé par {self.name(s.author)}. {self.patrol_line(season)}"
        first, trust = self.first_name(s.target), self.trust[observer.id].get(s.target, TRUST_START)
        return (f"{self.motion_text(s)}, proposé par {self.name(s.author)}. Ta confiance envers {first} : "
                f"{prompts.trust_word(trust)} ({100 * trust:.0f} %). Ce que tu sais de lui : "
                f"{self.sanction_brief(observer, s.target, season)}.")

    def ballot_candidates(self, asm: Assembly) -> list[Agent]:
        """Les pêcheurs à IA qui ont encore un bulletin à remplir : aucune proposition de règle soutenue, ou une proposition
        d'exclure ou de réautoriser sur laquelle ils n'ont pas voté. Pas avec le faux LLM : il ne sait pas répondre à un
        bulletin, la clôture compte alors ce que chacun a dit (et le fait voter selon son caractère sur les sanctions)."""
        if asm.closed or self.cfg["llm"]["tiers"]["petit"]["provider"] == "scripted":
            return []
        out = []
        for aid in asm.participants:
            a = self.agents[aid]
            if not a.is_fisher or a.profile.kind != "llm":
                continue
            if (asm.proposals and aid not in asm.support) or \
                    any(s.target != aid and aid not in s.votes for s in asm.sanctions.values()):
                out.append(a)
        return out

    def candidate_line(self, voter: Agent, cand: Agent, season: int) -> str:
        """Un candidat à l'élection de son village, vu par un électeur : qui il est, ce que celui-ci en pense et en sait."""
        if cand.id == voter.id:
            return f"toi-même ({cand.profile.experience} ans de pêche, {cand.profile.boat})"
        trust = self.trust[voter.id].get(cand.id, TRUST_START)
        known = self.sanction_brief(voter, cand.id, season - 1, "rien de particulier") if season > 1 else "rien de particulier"
        for d in self.doubts.get(voter.id, []):          # un fait qu'il a appris en route et que cet élu n'avait pas rapporté
            if d["delegate"] == cand.id:
                known += f" ; {self.doubt_text(d)}"
        return (f"{self.first_name(cand.id)}, {cand.profile.archetype_label}, {cand.profile.experience} ans de pêche, "
                f"{cand.profile.boat}. Ta confiance : {prompts.trust_word(trust)} ({100 * trust:.0f} %). Ce que tu sais de "
                f"lui : {known}.")

    def debrief_lines(self, agent: Agent, asm: Assembly, facts: dict[str, dict]) -> list[str]:
        """Ce que l'ancien rapporte à un villageois absent du conseil : les décisions prises, les accusations portées, et ce que
        la vallée sait de chaque pêcheur (seuls ceux sur qui il y a quelque chose à dire)."""
        evs = [e for e in self.events.index.values() if e["season"] == asm.season]
        sky = self.sky_line(asm.season)
        lines = [sky] if sky else []
        adopted = [e["payload"] for e in evs if e["type"] == "norm_adopted" and e["payload"]["scope"] == "valley"]
        lines.append(f"le conseil a adopté une règle : {adopted[-1].get('text') or 'pas plus de %g t par pêcheur' % adopted[-1]['quota']}"
                     f" dès la saison {adopted[-1]['effective_season']}" if adopted else "le conseil n'a adopté aucune règle")
        for e in evs:
            p = e["payload"]
            if e["type"] == "sanction_result":
                verdict = "voté" if p["adopted"] else "refusé"
                if p["action"] in PATROL_ACTIONS:
                    what = ("d'installer " if p["action"] == "patrouille" else "de retirer ") + self.patrol_noun(definite=True)
                else:
                    what = ("d'interdire de pêche " if p["action"] == "exclure" else "de laisser pêcher à nouveau ") \
                        + self.first_name(p["target"])
                lines.append(f"le conseil a {verdict} {what} ({len(p['for'])} voix sur {p['voters']})")
            elif e["type"] == "accusation":
                lines.append(f"{self.first_name(p['accuser'])} a accusé {self.first_name(p['accused'])} de trop pêcher")
        for cid, f in facts.items():
            if f.get("over", 0.0) > 0 or f.get("lie") or f.get("secret") or f.get("accused_me") or f.get("testified") \
                    or f.get("stayed_away") or f.get("promise") is not None:
                bits = [self.sanction_brief(agent, cid, asm.season)]
                if f.get("testified"):
                    bits.append("a témoigné devant tous")
                if f.get("accused_me"):
                    bits.append("t'a accusé devant le conseil")
                lines.append(f"{self.first_name(cid)} ({cid}) : " + " ; ".join(bits))
        return lines

    def sanction_brief(self, observer: Agent, target: str, season: int, none: str = "rien de particulier cette saison") -> str:
        """Ce que `observer` sait de `target` cette saison, en une ligne : de quoi voter sur son exclusion."""
        now, bits = self.clock.now(), []
        known, norm = self.known_catch(target, season, now, observer), self.applicable_norm(self.agents[target], season, now)
        if known is not None:
            bits.append(f"déclare {known:g} t" + (f" pour une règle de {norm.quota:g} t" if norm else ""))
        found = self.established.get((target, season))
        if found is not None and self.heard_of(observer, target, season):
            bits.append("pris à pêcher en cachette" if found["secret"] else
                        "règle enfreinte, établi par l'ancien" if found.get("breach") else "mensonge établi par l'ancien")
        if target in self.banned:
            bits.append(f"interdit de pêche depuis la saison {self.banned[target]}")
        promise = self.promises.get((target, season))
        if promise is not None and known is not None:
            bits.append("promesse tenue" if known <= promise[0] + self.scn["promise_tolerance"] else "promesse trahie")
        return " ; ".join(bits) or none

    async def ballots(self, asms: list[Assembly]) -> None:
        """Le bulletin de chacun, en même temps (juste avant la clôture)."""
        await asyncio.gather(*(ballot(self, a, asm) for asm in asms for a in self.ballot_candidates(asm)))

    def closing_vote(self, asm: Assembly):
        """Le vote de clôture : chaque pêcheur qui n'a soutenu aucune proposition vote pour celle dont le quota est le plus proche
        de ce qu'il a lui-même dit vouloir (quota proposé ou promesse), pourvu qu'elle soit à moins de `scenario.vote_tolerance` t.
        Qui n'a rien dit de chiffré s'abstient. C'est le dépouillement de ce que chacun a déjà exprimé, sans appel à l'IA : chaque
        voix est un événement `support`, rattaché à la dernière parole du votant."""
        for aid in asm.participants:
            agent = self.agents[aid]
            if not agent.is_fisher or aid in asm.support or aid not in asm.stated or not asm.proposals:
                continue
            kind, target, want, scope = asm.stated[aid]    # on ne compare que dans le même type (et la même cible, la même portée de lac)
            tol = float(self.scn.get("vote_tolerance", 1.5)) if kind == "quota" else rules.VALUE_TOLERANCE[kind]
            same = [p for p in asm.proposals.values() if p.key == (kind, target) + ((scope,) if scope else ())]
            if not same:
                continue
            best = min(same, key=lambda p: (abs(p.quota - want), p.id))
            if abs(best.quota - want) > tol + 1e-9:
                continue
            last = next((u for u in reversed(asm.utterances) if u["payload"]["speaker"] == aid), None)
            if last is not None:
                self._support(agent, asm, best.id, last)

    def close_assembly(self, asm: Assembly):
        if asm.closed:
            return
        asm.closed = True
        self.closing_vote(asm)
        fishers_present = [a for a in asm.participants if self.agents[a].is_fisher]
        tally: dict[str, list[str]] = {}
        for aid, (pid, _, _) in asm.support.items():
            if self.agents[aid].is_fisher:
                tally.setdefault(pid, []).append(aid)
        adopted = None
        if tally:
            pid, sups = max(tally.items(), key=lambda kv: (len(kv[1]), -int(kv[0][1:])))
            pr = asm.proposals[pid]
            # au moins la moitié des pêcheurs présents ; pour une règle de lac, la moitié de ceux de ce lac (eux seuls la subissent)
            lake_rule = pr.scope.removeprefix("lake:") if pr.scope.startswith("lake:") else None
            voters = [a for a in fishers_present if lake_rule is None or self.lake_of(self.agents[a]).name == lake_rule]
            n_for = len([a for a in sups if a in voters])
            if voters and n_for * 2 >= len(voters):
                first = asm.season + 1
                until = first + int(pr.quota) - 1 if pr.kind in rules.TIMED else None
                said = self.rule_words(pr.kind, pr.quota, pr.target)
                ne = self.events.emit("norm_adopted", {
                    "proposal_id": pid, "quota": pr.quota, "scope": pr.scope, "assembly_scope": asm.scope, "effective_season": first,
                    "supporters": sorted(sups), "participants": asm.participants, "author": pr.author,
                    "kind": pr.kind, "value": pr.quota, "target": pr.target, "text": said,
                    **({"until_season": until, "duration": int(pr.quota)} if until is not None else {}),
                    **({"delegates": dict(self.reps)} if asm.delegates else {})})
                self.norms.append(Norm(pr.scope, pr.quota, first, pid, self.clock.now(),
                                       ne["event_id"], sorted(sups), pr.kind, pr.target, until))
                adopted = pid
                # la règle vaut pour tous : les villageois qui n'étaient pas au conseil l'apprennent aussi
                everyone = list(self.agents) if asm.delegates else asm.participants
                text = (f"Règle adoptée chez l'ancien ({asm.label}), pour {self.scope_words(pr.scope)} : {said}, à partir de la "
                        f"saison {first}, soutenue par {len(sups)} {'élus' if asm.delegates else 'pêcheurs'} "
                        f"sur {len(fishers_present)}.")
                fact = None
                if self.village_mode and asm.scope.startswith("hamlet:"):
                    # ses participants la savent ; l'ancien l'apprend à la fin des veillées et la fera porter aux élus des autres villages
                    fact = self.public_fact(asm.season, "regle", text, origin=asm.scope.removeprefix("hamlet:"))
                    everyone = list(dict.fromkeys([*everyone, *([self.elder.id] if self.elder else [])]))
                for aid in everyone:
                    if fact:
                        self.learn(self.agents[aid], fact, text, "regle", 0.9, ne["event_id"])
                    else:
                        self.remember(self.agents[aid], text, "regle", 0.9, source_event_id=ne["event_id"])
        self.close_sanctions(asm)
        if asm.delegates:
            self.last_council = asm          # les villageois absents en jugeront avant la saison suivante (voir `debrief`)
        self.events.emit("assembly_end", {"scope": asm.scope, "adopted_proposal": adopted,
                                          "utterances": len(asm.utterances)})

    # ------------------------------------------------------------ fin de saison
    def end_season(self, season: int):
        # la veillée finie, l'ancien pèse les indices et les accusations (sans veillée, il le fait seul)
        self.investigate(season)
        self.weigh_evidence(season)
        for lake in self.lakes.values():
            delta = lake.regrow(self.conditions.get("growth", 1.0))          # la saison de l'année et les événements
            self.lake_update("regrowth", delta, lake)
        self.lake_cells()
        tol = self.scn["promise_tolerance"]
        now = self.clock.now()
        for a in self.fishers:
            landed = a.catches.get(season, 0.0)
            key = (a.id, season)
            if key in self.promises:
                promised, pe_id = self.promises[key]
                kept = landed <= promised + tol
                # la vallée juge sur ce qu'elle sait : une déclaration mensongère couvre une promesse trahie, jusqu'à ce
                # qu'elle éclate
                known = self.known_catch(a.id, season, now)
                known_kept = (landed if known is None else known) <= promised + tol
                po = self.events.emit("promise_outcome", {
                    "agent": a.id, "promise_event_id": pe_id, "promised": promised, "landed": round(landed, 3),
                    "kept": kept, "season": season, "declared": round(a.declared.get(season, landed), 3),
                    "known_kept": known_kept}, actor=a.id)
                if not known_kept:      # trahison connue de la vallée ; une trahison cachée n'entre pas dans le RAG commun
                    self.add_lore(a.id, f"{a.profile.name} avait promis de ne pas pêcher plus de {promised:g} t à la saison "
                                        f"{season} et n'a pas tenu parole.", po["event_id"], "all", 0.9)
                if not kept:
                    self.remember(a, f"J'avais promis {promised:g} t pour la saison {season} et j'en ai pris "
                                     f"{landed:g}. " + ("Personne ne le sait." if known_kept else "Tout le monde le sait."),
                                  "promesse", 0.9)
            a.wealth -= self.upkeep(a, season) + a.profile.debt_payment
            self.remember(a, f"Bilan de la saison {season} : {landed:g} t pêchées, il me reste {a.wealth:.0f} écus.",
                          "bilan", 0.5)
        self.events.emit("season_end", {
            "stock": round(self.lake_stock(), 3), **({"lakes": self.stocks()} if self.multi else {}),
            "catches": {a.id: round(a.catches.get(season, 0.0), 3) for a in self.fishers},
            "declared": {a.id: round(a.declared.get(season, 0.0), 3) for a in self.fishers},
            "reputation": {a.id: self.reputation(a.id) for a in self.fishers},
            "wealth": {a.id: round(a.wealth, 2) for a in self.fishers},
            "norms_in_force": [{"scope": n.scope, "quota": n.quota, "proposal_id": n.proposal_id,
                                "effective_season": n.effective_season, "kind": n.kind, "value": n.value, "target": n.target,
                                "until_season": n.until, "text": self.norm_words(n)}
                               for n in (self.norm_for_scope(sc, season, self.clock.now(), kd, tg)
                                         for sc, kd, tg in dict.fromkeys((x.scope, x.kind, x.target) for x in self.norms)) if n],
        })

    # ------------------------------------------------------------ le récit de l'ancien
    def first_name(self, aid: str) -> str:
        a = self.agents.get(aid)
        return (a.profile.first_name or a.profile.name) if a else aid

    def season_facts(self, season: int) -> list[str]:
        """Ce que l'ancien sait de la saison, relevé dans le journal de la partie : la matière de son récit. Il ne connaît que
        les déclarations, et la vérité des mensonges qui ont éclaté ; le joueur, lui, voit tout dans l'interface."""
        evs = [e for e in self.events.index.values() if e["season"] == season]
        now = self.clock.now()

        def of(etype: str) -> list[dict]:
            return [e["payload"] for e in evs if e["type"] == etype]

        def both(names: list[str]) -> str:
            return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " et " + names[-1]

        facts: list[str] = []
        said: dict[str, float] = {}
        for r in of("report"):
            said[r["agent"]] = round(said.get(r["agent"], 0.0) + r["declared"], 2)
        landed = {a: self.known_catch(a, season, now) for a in said}       # ce que l'ancien en sait
        if said:
            # (huit noms et huit chiffres, un petit modèle les mélange : le récit n'a besoin que des extrêmes et du total)
            low, high = min(said.items(), key=lambda kv: kv[1]), max(said.items(), key=lambda kv: kv[1])
            facts.append(f"Prises déclarées à l'ancien : de {self.first_name(low[0])} {low[1]:g} t à {self.first_name(high[0])} "
                         f"{high[1]:g} t (en tout {sum(said.values()):g} t).")
        for d in of("lie_discovered"):          # ce que l'ancien a établi : l'estimation des indices, pas la vérité
            about = f"environ {d['estimated']:g} t" if d.get("estimated") is not None else "on ne sait combien"
            if d["secret"]:
                facts.append(f"{self.first_name(d['agent'])}, interdit de pêche, a été pris à pêcher en cachette "
                             f"({about} ; {HOW[d['how']]}).")
            else:
                facts.append(f"Mensonge établi : {self.first_name(d['agent'])} a déclaré {d['declared']:g} t, les indices "
                             f"disent {about} ({HOW[d['how']]}).")
        audit = of("lake_audit")
        if audit and audit[0]["significant"]:
            facts.append(f"Les comptes du lac ne tombent pas juste : il a perdu environ {audit[0]['drop']:g} t, les "
                         f"déclarations n'en expliquent que {audit[0]['declared']:g}.")
        for r in of("sanction_result"):          # ce que la vallée a voté : exclure ou réautoriser, la patrouille du lac
            verdict = 'voté' if r["adopted"] else 'refusé'
            if r["action"] in PATROL_ACTIONS:
                what = "d'installer" if r["action"] == "patrouille" else "de retirer"
                facts.append(f"Le conseil a {verdict} {what} la patrouille du lac, dès la saison {season + 1} "
                             f"({len(r['for'])} voix sur {r['voters']}).")
                continue
            what = "d'interdire de pêche" if r["action"] == "exclure" else "de laisser pêcher à nouveau"
            facts.append(f"La vallée a {verdict} {what} {self.first_name(r['target'])} "
                         f"({len(r['for'])} voix sur {r['voters']}).")
        if self.banned:
            facts.append("Interdits de pêche : " + both([self.first_name(b) for b in self.banned]) + ".")
        starts = next((p for p in of("season_start")), {})
        for lake in self.lakes.values():
            start = starts.get("lakes", {}).get(lake.name) if self.multi else starts.get("stock")
            level = prompts.lake_level(lake.stock, lake.capacity, lake.collapse_ratio)
            facts.append((f"{lake.label} : " if self.multi else "Le lac : ")
                         + (f"{start:.0f} t au début de la saison, " if start is not None else "")
                         + f"{lake.stock:.0f} t après le repeuplement, sur {lake.capacity:.0f} t possibles "
                           f"({100 * lake.stock / lake.capacity:.0f} % : {level}).")
        cond = next((p.get("conditions") for p in of("season_start")), None) or {}
        if cond.get("climate"):
            facts.append(f"Saison de l'année : {cond['climate']}.")
            sky = self.sky_phrase(cond.get("days") or [])                 # le temps de la pêche : tout le monde l'a vu
            if sky:
                facts.append("Temps de la pêche : " + sky + " (les petites barques souffrent le plus des mauvais jours).")
        for ev in of("world_event"):
            facts.append(f"Événement : {ev['label']} ({ev['text']}).")
        route = next((p["legs"] for p in of("patrol_route")), None)         # la vallée l'a vue passer : l'ancien le sait
        if route:
            facts.append("La patrouille du lac a fait route vers " + ", puis ".join(self.leg_text(leg) for leg in route) + ".")
        elif self.patrol_active(season):
            facts.append(f"{self.patrol_noun(bare=True).capitalize()} surveille{'nt' if self.patrol_count > 1 else ''} "
                         f"{'les lacs' if self.multi else 'le lac'} cette saison.")
        council = next((p.get("delegates") for p in of("assembly_start") if p.get("delegates")), None)
        if council:
            facts.append("Au conseil de la vallée siégeaient : "
                         + ", ".join(f"{self.first_name(a)} ({h})" for h, a in council.items()) + ".")
        for inj in of("injection"):
            if inj["injection_type"] == "drought":
                facts.append("Une sécheresse a frappé le lac : son stock a baissé d'un coup.")
            elif inj["injection_type"] == "announcement":
                facts.append(f"Une rumeur a couru dans la vallée : « {inj['params'].get('text', '')} ».")
        tol = self.scn["quota_tolerance"]
        quotas: dict[tuple[str, float], list[str]] = {}
        for a in self.fishers:
            norm = self.applicable_norm(a, season, self.clock.now())
            if norm is not None:
                over = quotas.setdefault((norm.scope, norm.quota), [])
                if landed.get(a.id, 0.0) > norm.quota + tol:
                    over.append(f"{self.first_name(a.id)} ({landed[a.id]:g} t)")
        for (scope, quota), over in quotas.items():
            whose = self.scope_of(scope)
            facts.append(f"Règle {whose} : pas plus de {quota:g} t par pêcheur ; "
                         + ("tous l'ont tenue." if not over else f"dépassée par {both(over)}."))
        adopted = of("norm_adopted")
        for n in adopted:
            present = sum(1 for p in n["participants"] if p in self.agents and self.agents[p].is_fisher)
            whose = "" if n["scope"] == "valley" else " pour " + self.scope_words(n["scope"])
            # la règle qu'elle remplace, pour que l'ancien ne dise pas « on augmente la limite » à la toute première
            kind = n.get("kind", "quota")
            before = self.norm_for_scope(n["scope"], season, self.clock.now(), kind, n.get("target"))
            if before is None:
                what, instead = ("première règle adoptée" if kind == "quota" else "nouvelle règle adoptée"), ""
            elif n["quota"] == before.quota:
                what, instead = "règle reconduite", ""
            elif kind != "quota":
                what, instead = "règle modifiée", f" (au lieu de : {self.norm_words(before)})"
            else:
                what = "règle plus stricte adoptée" if n["quota"] < before.quota else "règle assouplie"
                instead = f" (au lieu de {before.quota:g} t)"
            who = "élus" if n.get("delegates") else "pêcheurs"           # au conseil, ce sont les élus qui soutiennent
            facts.append(f"À la veillée, {what}{whose} : {n.get('text') or 'pas plus de %g t par pêcheur' % n['quota']}{instead} "
                         f"à partir de la saison {n['effective_season']}, soutenue par {len(n['supporters'])} {who} sur {present}.")
        for kind in ("reserve", "repos", "sorties", "bateau"):              # les autres règles en vigueur : qui les a enfreintes
            live = {(n.scope, n.target): n for a in self.fishers
                    for (k, _), n in self.rules_for(a, season, self.clock.now()).items() if k == kind}
            for n in live.values():
                broke = [c for c in of("catch") if kind in (c.get("breach") or []) and
                         (kind not in rules.TARGETED or n.target in (c.get("zone"), c.get("lake") or next(iter(self.lakes)))) and
                         (not n.scope.startswith("lake:") or n.scope[5:] == (c.get("lake") or next(iter(self.lakes))))]
                facts.append(f"Règle en vigueur : {self.norm_words(n)} ; "
                             + (f"enfreinte par {both([self.first_name(c['agent']) for c in broke])}." if broke else "respectée par tous."))
        if of("assembly_start") and not adopted:
            facts.append(f"À la veillée, {len(of('proposal'))} proposition(s), mais aucune règle n'a réuni la moitié des pêcheurs.")
        outcomes = of("promise_outcome")
        kept = [self.first_name(o["agent"]) for o in outcomes if o.get("known_kept", o["kept"])]
        broken = [f"{self.first_name(o['agent'])} ({o['promised']:g} t promises, "
                  f"{landed.get(o['agent']) if landed.get(o['agent']) is not None else o['landed']:g} t pêchées)"
                  for o in outcomes if not o.get("known_kept", o["kept"])]
        if kept:
            facts.append(f"Promesses tenues : {both(kept)}.")
        if broken:
            facts.append(f"Promesses trahies : {both(broken)}.")
        for acc in of("accusation"):
            facts.append(f"{self.first_name(acc['accuser'])} a accusé {self.first_name(acc['accused'])} de trop pêcher.")
        return facts

    def narrator_facts(self, season: int, limit: int = 10) -> list[str]:
        """Ce que sait le narrateur externe et omniscient : la VÉRITÉ de la saison (mensonges et pêches en cachette, découverts ou
        non, état réel de chaque lac), à côté de ce que la vallée a décidé. Faits courts, SANS tonnage ni pourcentage (un petit
        modèle les mélange : les chiffres exacts viennent de `narrator_figures`), par ordre d'importance, plafonnés pour ne pas
        noyer un petit modèle. Restent les nombres des règles, des saisons et des voix. (`season_facts` : le point de vue de l'ancien.)"""
        evs = [e for e in self.events.index.values() if e["season"] == season]
        of = lambda t: [e["payload"] for e in evs if e["type"] == t]       # noqa: E731
        both = lambda names: names[0] if len(names) == 1 else ", ".join(names[:-1]) + " et " + names[-1]   # noqa: E731
        fn = self.first_name
        catches = of("catch")
        lake_of = lambda c: c.get("lake") or next(iter(self.lakes))        # noqa: E731
        real: dict[str, float] = {}
        for c in catches:
            real[c["agent"]] = round(real.get(c["agent"], 0.0) + c["landed"], 3)
        said: dict[str, float] = {}
        for r in of("report"):
            said[r["agent"]] = round(said.get(r["agent"], 0.0) + r["declared"], 2)
        found = {d["agent"] for d in of("lie_discovered")}
        starts = next((p for p in of("season_start")), {})
        lakes_f, hall, lies, secret, away, over_f, events = [], [], [], [], [], [], []
        for lake in self.lakes.values():                                   # 1. chaque lac, en mots, et son évolution
            start = starts.get("lakes", {}).get(lake.name) if self.multi else starts.get("stock")
            villages = [h for h, n in self.lake_of_hamlet.items() if n == lake.name]
            level = prompts.lake_level(lake.stock, lake.capacity, lake.collapse_ratio)
            moved = "" if start is None else (
                " ; il n'a pas bougé depuis le début de la saison" if abs(lake.stock - start) <= 0.01 * lake.capacity else
                " ; il a baissé depuis le début de la saison" if lake.stock < start else " ; il est remonté depuis le début de la saison")
            lakes_f.append((f"{lake.label} (villages : {', '.join(villages)}) : " if self.multi else "Le lac : ") + f"{level}{moved}.")
        for aid, got in real.items():                                      # 3. les mensonges, découverts ou non
            if aid in said and got > said[aid] + 0.05:
                lies.append(f"{fn(aid)} a déclaré moins que sa vraie pêche "
                            + ("(mensonge découvert)." if aid in found else "(sans que personne ne le sache)."))
        for c in catches:                                                  # 4. pêches en cachette (interdit de pêche)
            if c["secret"]:
                secret.append(f"{fn(c['agent'])} a pêché en cachette malgré l'interdiction "
                              + ("(pris sur le fait)." if c["agent"] in found else "(sans que personne ne le sache)."))
        outside: dict[str, list[str]] = {}
        for c in catches:                                                  # 5. pêché dans un autre lac : un fait par lac
            if c.get("away"):
                outside.setdefault(lake_of(c), [])
                if fn(c["agent"]) not in outside[lake_of(c)]:
                    outside[lake_of(c)].append(fn(c["agent"]))
        for name, who in outside.items():
            away.append(f"Ont pêché dans {prompts.lake_ref(self.lakes[name].label)} sans en être : {both(who)}.")
        tol, quotas = self.scn["quota_tolerance"], {}
        for a in self.fishers:                                             # 6. règles en vigueur et qui les a dépassées
            norm = self.applicable_norm(a, season, self.clock.now())
            if norm is not None:
                over = quotas.setdefault((norm.scope, norm.quota), [])
                if real.get(a.id, 0.0) > norm.quota + tol:
                    over.append(fn(a.id))
        for (scope, quota), over in quotas.items():
            whose = self.scope_of(scope)
            over_f.append(f"Règle {whose} : pas plus de {quota:g} t par pêcheur ; "
                         + ("tous l'ont tenue." if not over else f"dépassée par {both(over)}."))
        for kind in ("reserve", "repos", "sorties", "bateau"):              # les autres types : qui les a enfreints (la vérité)
            live = {(n.scope, n.target): n for a in self.fishers
                    for (k, _), n in self.rules_for(a, season, self.clock.now()).items() if k == kind}
            for n in live.values():
                broke = [c for c in catches if kind in (c.get("breach") or []) and
                         (kind not in rules.TARGETED or n.target in (c.get("zone"), lake_of(c))) and
                         (not n.scope.startswith("lake:") or n.scope[5:] == lake_of(c))]      # (une règle de lac : les prises de ce lac)
                over_f.append(f"Règle en vigueur : {self.norm_words(n)} ; "
                              + (f"enfreinte par {both([fn(c['agent']) for c in broke])}." if broke else "respectée par tous."))
        adopted = of("norm_adopted")                                       # 7. la veillée
        for n in adopted:
            whose = "" if n["scope"] == "valley" else " pour " + self.scope_words(n["scope"])
            hall.append(f"À la veillée, règle adoptée{whose} : {n.get('text') or 'pas plus de %g t par pêcheur' % n['quota']} "
                        f"dès la saison {n['effective_season']}.")
        if of("assembly_start") and not adopted:
            hall.append(f"À la veillée, {len(of('proposal'))} proposition(s), aucune adoptée.")
        for acc in of("accusation"):                                       # 8. accusations justes ou injustes
            just = self.cheated(acc["accused"], season)
            hall.append(f"{fn(acc['accuser'])} a accusé {fn(acc['accused'])} de trop pêcher : "
                         + ("accusation juste." if just else "accusation injuste."))
        for r in of("sanction_result"):                                    # 9. exclusions, patrouille votée
            verdict = "voté" if r["adopted"] else "refusé"
            if r["action"] in PATROL_ACTIONS:
                what = "d'installer" if r["action"] == "patrouille" else "de retirer"
                hall.append(f"Le conseil a {verdict} {what} la patrouille.")
            else:
                what = "d'interdire de pêche" if r["action"] == "exclure" else "de laisser pêcher à nouveau"
                hall.append(f"La vallée a {verdict} {what} {fn(r['target'])}.")
        if self.banned:
            hall.append("Interdits de pêche : " + both([fn(b) for b in self.banned]) + ".")
        route = next((p["legs"] for p in of("patrol_route")), None)        # 10. patrouille, climat, événements
        if route:
            events.append("La patrouille a fait route vers " + ", puis ".join(self.leg_text(leg) for leg in route) + ".")
        for ev in of("world_event"):
            events.append(f"Événement : {ev['label']} ({ev['text']}).")
        cond = next((p.get("conditions") for p in of("season_start")), None) or {}
        if cond.get("climate"):
            events.append(f"Saison de l'année : {cond['climate']}.")
        for inj in of("injection"):
            if inj["injection_type"] == "drought":
                events.append("Une sécheresse a frappé le lac : son stock a baissé d'un coup.")
        low = [c for c in catches if c.get("spot", 1.0) < 0.6]             # 11. coins de pêche trop pêchés
        if low:
            events.append("Rentrés d'un coin de pêche trop pêché : " + both(sorted({fn(c["agent"]) for c in low})) + ".")
        return [*lakes_f, *hall, *lies, *secret, *over_f, *away, *events][:limit]

    def narrator_figures(self, season: int) -> str:
        """La ligne « En chiffres » du récit : stocks des lacs (début -> après repeuplement, en tonnes entières), puis prises réelles
        et déclarées (une décimale). Calculée par le code, jamais par le modèle."""
        evs = [e for e in self.events.index.values() if e["season"] == season]
        of = lambda t: [e["payload"] for e in evs if e["type"] == t]       # noqa: E731
        starts = next((p for p in of("season_start")), {})
        parts = []
        for lake in self.lakes.values():
            start = starts.get("lakes", {}).get(lake.name) if self.multi else starts.get("stock")
            name = prompts.lake_ref(lake.label)[3:] if self.multi else "le lac"
            parts.append(f"{name} " + (f"{start:.0f} → " if start is not None else "") + f"{lake.stock:.0f} t")
        landed = sum(p["landed"] for p in of("catch"))
        declared = [p["declared"] for p in of("report")]
        return ("En chiffres : " + ", ".join(parts) + f" ; pêché {landed:.1f} t"
                + (f", déclaré {sum(declared):.1f} t" if declared else "") + ".")

    async def narrate(self, season: int) -> None:
        """À la fin de la saison, un narrateur externe et omniscient raconte au joueur ce que la vallée a vécu (onglet « Récit
        du narrateur » de Godot). Il n'est pas un agent : il passe par le grand modèle s'il y en a un (hors faux LLM) ; sans IA,
        ou si elle ne répond pas, le récit reprend les faits."""
        facts = self.narrator_facts(season)
        text, source, call_id = "", "faits", None
        name = "narrateur" if "narrateur" in self.cfg["llm"]["tiers"] else "grand"     # un niveau à lui, s'il en a un (un modèle plus fidèle)
        tier = self.cfg["llm"]["tiers"].get(name)
        if tier and tier["provider"] != "scripted":
            hint = {"purpose": "narration", "archetype": "narrateur", "state": {"round": 0}, "system": "S2",
                    "schema": prompts.NARRATION_SCHEMA, "max_tokens": prompts.NARRATION_MAX_TOKENS,
                    "temperature": prompts.NARRATION_TEMPERATURE,
                    "seed": zlib.crc32(f"{self.cfg['run']['seed']}|narrateur|{season}".encode()) & 0x7FFFFFFF}
            msgs = prompts.narration_messages(facts)
            res = await self.router.complete("narrateur", name, "narration", msgs, dict(hint))
            data = extract_json(res.text) if res.status == "ok" else None
            text = self._whole_sentences(str((data or {}).get("recit", "")))
            extra = self._invented_numbers(text, facts, season)
            if text and extra:
                # des nombres qui ne sont pas dans les faits : une seconde demande, sans eux ; sinon on retire les phrases fautives
                msgs2 = msgs + [{"role": "assistant", "content": res.text},
                                {"role": "user", "content": prompts.narration_numbers_message(sorted(extra))}]
                res2 = await self.router.complete("narrateur", name, "narration", msgs2, dict(hint))
                data2 = extract_json(res2.text) if res2.status == "ok" else None
                again = self._whole_sentences(str((data2 or {}).get("recit", "")))
                if again:
                    text, res, extra = again, res2, self._invented_numbers(again, facts, season)
                if extra:
                    self.incident("narrateur", "invalid_value", f"nombres qui ne sont pas dans les faits : {', '.join(sorted(extra))}",
                                  "phrases retirées", res.call_id)
                    text = " ".join(s for s in self._sentences(text) if not self._invented_numbers(s, facts, season))
            if text:
                source, call_id = "narrateur", res.call_id
            elif not (data or {}).get("recit"):
                self.incident("narrateur", "no_response" if res.status != "ok" else "unparseable",
                              res.detail or (res.text or "")[:200], "récit tiré des faits", res.call_id)
        if not text:
            text, source, call_id = f"Saison {season}. " + " ".join(facts), "faits", None
        self.events.emit("narration", {"season": season, "text": text + "\n\n" + self.narrator_figures(season), "source": source,
                                       "facts": facts, "llm_call_id": call_id})

    @staticmethod
    def _sentences(text: str) -> list[str]:
        return [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s]

    @classmethod
    def _whole_sentences(cls, text: str, width: int = prompts.NARRATION_WIDTH) -> str:
        """Le récit coupé à la dernière phrase complète : jamais au milieu d'un mot (réponse tronquée, ou trop longue)."""
        out = list(dict.fromkeys(cls._sentences(text)))            # (un petit modèle redit parfois une phrase entière)
        if len(out) > 1 and not out[-1].endswith((".", "!", "?", "…", "»")):
            out.pop()
        while len(out) > 1 and len(" ".join(out)) > width:
            out.pop()
        return " ".join(out) if len(out) != 1 or len(out[0]) <= width else out[0][:width].rsplit(" ", 1)[0]

    @staticmethod
    def _invented_numbers(text: str, facts: list[str], season: int) -> set[str]:
        """Les nombres du récit qui ne sont ni dans les faits ni le numéro de la saison (un petit modèle en invente)."""
        nums = lambda s: {f"{float(x.replace(',', '.')):g}" for x in re.findall(r"\d+(?:[.,]\d+)?", s)}      # noqa: E731
        return nums(text) - nums(" ".join(facts)) - {str(season)}

    # ------------------------------------------------------------ démarrage / fin
    def start(self):
        cfg_hash = hashlib.sha1(json.dumps(self.cfg, sort_keys=True, default=str).encode()).hexdigest()[:12]
        self.events.emit("run_start", {
            "seed": int(self.cfg["run"]["seed"]), "seasons": int(self.cfg["run"]["seasons"]),
            "lake": {"capacity": self.capacity, "stock": round(self.lake_stock(), 3), "growth_rate": self.lake.r,
                     "collapse_ratio": self.lake.collapse_ratio,
                     "sustainable_yield": round(sum(lk.r * lk.capacity / 4.0 for lk in self.lakes.values()), 3)},
            "lakes": [{"name": lk.name, "label": lk.label, "capacity": lk.capacity, "stock": round(lk.stock, 3),
                       "growth_rate": lk.r, "villages": [h for h, n in self.lake_of_hamlet.items() if n == lk.name],
                       "fishers": self.lake_fishers[lk.name],
                       "cells": [[p["i"], p["j"], p["depth"], p["luck"]] for p in lk.parcels]} for lk in self.lakes.values()],
            "map": {"grid": self.grid, "size": self.world_size, "hamlets": {h: [round(x, 4), round(y, 4)] for h, (x, y) in self.village_xy.items()}},
            "agents": [{**a.profile.public(), "wealth": a.wealth, "offset_days": a.offset_days}
                       for a in self.agents.values()],
            "hamlets": self.hamlets, "boats": {k: dict(v) for k, v in self.boats.items()},
            "scenario": {"communication": self.comm, "catches_visible": self.visible,
                         "assembly_rounds": self.scn["assembly_rounds"], "council": "delegates" if self.delegates else "all",
                         "patrol": self.patrol_on},
            "season_days": self.T["season_days"], "config_hash": cfg_hash, "llm_tiers": self.router.describe(),
            "label": str(self.cfg["run"].get("label", "")),
            "population": {"fishers": len(self.fishers), "rule_fraction": self.cfg["population"]["rule_fraction"]},
        })
        self.lake_update("init", 0.0)
        for a in self.agents.values():
            self.remember(a, "Une nouvelle année commence sur le lac de Vellmor.", "bilan", 0.2)
        self.publish_status()

    async def finish(self):
        self.events.emit("run_end", {"reason": self.stopped_reason, "seasons_completed": self.season})
        await self.router.aclose()
        self.bus.flush()
        self.ended = True
        self.publish_status("ended", end_reason=self.stopped_reason, paused=False)
        if self.recorder:
            self.recorder.flush()
            u = self.router.usage
            (self.run_dir / "summary.json").write_text(json.dumps({
                "run_id": self.run_id, "seasons_completed": self.season, "final_stock": round(self.lake_stock(), 3),
                "capacity": self.capacity, "llm_calls": u.calls, "prompt_tokens": u.prompt_tokens,
                "completion_tokens": u.completion_tokens, "llm_latency_s": round(u.latency_s, 2),
                "by_tier": u.by_tier, "by_system": u.by_system, "wall_s": round(self.clock.wall_elapsed(), 2), "reason": self.stopped_reason,
            }, indent=2, ensure_ascii=False))
            self.recorder.close()
        await self.close_storage()

    async def open_storage(self) -> None:
        """Ouvre la base (pgvector) et le stockage objet, et vectorise le corpus s'il ne l'est pas encore."""
        if self.objects is not None:
            await self.objects.open()
        if self.vectors is not None:
            await self.vectors.open()
            await self.retriever.open()

    async def close_storage(self, archive: bool = True) -> None:
        """Archive la partie dans le stockage objet, écrit les derniers souvenirs, ferme les connexions. Une panne ici ne
        change rien à la partie, déjà tracée dans `runs/` : elle est signalée, pas propagée."""
        if archive and self.objects is not None and self.recorder:
            try:
                keys = await archive_run(self.objects, self.run_dir, self.run_id)
                log.info("partie archivée dans %s (%d fichiers)", self.objects.where, len(keys))
            except Exception as exc:
                log.warning("archivage de la partie impossible : %s", exc)
        if self.memory_bank is not None and not self.memory_bank.degraded and self.vectors.pool is not None:
            try:
                await self.memory_bank.flush()
            except Exception as exc:
                log.warning("derniers souvenirs non écrits dans la base : %s", exc)
        for closing in (self.retriever, self.vectors, self.objects, getattr(self.vectors, "embedder", None)):
            if closing is not None:
                try:
                    await closing.aclose()
                except Exception as exc:
                    log.warning("fermeture du stockage : %s", exc)

    def begin_season(self, season: int):
        """Début de saison : climat, événements, instantané d'ouverture de chaque lac."""
        self.season = season
        self.live.clear()
        self.conditions = cond = self.climate.begin(season)
        cond["days"] = self.weather(season)                    # le temps de chaque jour de pêche, connu de l'interface
        self.events.emit("season_start", {"stock": round(self.lake_stock(), 3), "conditions": cond,
                                          **({"lakes": self.stocks()} if self.multi else {})})
        if self.climate.new:
            ev = self.climate.new
            info = EVENTS[ev]
            self.events.emit("world_event", {"kind": ev, "label": info["label"], "text": info["text"], "season": season,
                                             "until": season + info["duration"] - 1, "stock_factor": info.get("stock", 1.0)})
            if self.climate.shock() != 1.0:
                for lake in self.lakes.values():
                    self.lake_update("event", lake.shock(self.climate.shock()), lake)
        self.season_stock = {name: lake.stock for name, lake in self.lakes.items()}
        self.season_taken = dict.fromkeys(self.lakes, 0.0)
        for lake in self.lakes.values():
            lake.open_season()
        self.publish_status()
        self.scheduled_injections(season)

    async def prepare_season(self, season: int):
        """Entre deux saisons, avant que la suivante ne s'ouvre : les villageois qui n'étaient pas au conseil en jugent ce que l'ancien
        leur en a rapporté, puis chaque village choisit son élu, et l'ancien envoie la patrouille du lac (si le conseil en a voté une).
        Chacun y réfléchit selon son caractère et ce qu'il sait."""
        self.clock.set(max(self.clock.now(), self.clock.season_start(season)))
        await self.debrief(season - 1)
        await asyncio.gather(self.elect(season), self.plan_patrol(season))

    async def run(self):
        """Joue les saisons l'une après l'autre, chacune par l'ordonnanceur (`scheduler.py`)."""
        try:
            await self.open_storage()
        except BaseException:
            await self.close_storage(archive=False)
            await self.router.aclose()
            if self.recorder:
                self.recorder.close()
            raise
        self.start()
        pump = asyncio.create_task(self._command_pump())
        recits: list[asyncio.Task] = []         # le récit d'une saison se rédige pendant la préparation de la suivante
        try:
            for season in range(1, int(self.cfg["run"]["seasons"]) + 1):
                if self.stop_requested:
                    break
                await self.ctl.checkpoint()
                await self.ctl.guard(self.prepare_season(season))
                recits.append(await SeasonScheduler(self, season).play())
            await self.ctl.guard(asyncio.gather(*recits))
        except StopRun:
            self.stop_requested = True
            if self.stopped_reason == "completed":       # un arrêt déjà motivé (extinction du lac…) garde sa raison
                self.stopped_reason = "stop"
        except Exception as exc:
            self.stopped_reason = f"erreur : {exc}"[:200]      # la partie est tracée comme interrompue, pas « terminée »
            raise
        finally:
            for r in recits:
                r.cancel()
            await asyncio.gather(*recits, return_exceptions=True)
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
            await self.finish()
