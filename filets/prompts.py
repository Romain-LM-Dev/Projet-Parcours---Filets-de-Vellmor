"""Prompts des agents LLM (en français, rôle incarné, sortie JSON stricte).

Deux profils de réflexion (`llm.reflection`) :

* `complete` : réponses libres (1 à 3 phrases), contexte complet. C'est le profil de référence des expériences.
* `rapide`   : une phrase courte par champ de texte, contexte allégé, longueur de réponse bornée. Sur un modèle local,
  c'est la génération (≈ 17 tokens/s pour un 7B sur une carte de 6 Go) qui coûte le plus : des réponses trois fois plus
  courtes rendent chaque appel environ deux fois plus rapide.
"""
from __future__ import annotations

import math

from .lake import EXTINCT_BELOW
from .rules import DUREES, QUAND

WORLD = (
    "La vallée de Vellmor est fermée. Son lac est la seule réserve de poisson. {villages} se le partagent. "
    "Personne ne possède le lac et aucune loi n'encadre la pêche ; "
    "seuls comptent les accords que les villages passent entre eux, le soir, chez l'ancien. "
    "Le poisson se vend au marché de chaque village. Le lac se repeuple seul entre deux saisons, "
    "à condition qu'on lui en laisse le temps : les anciens disent qu'il se refait le mieux quand on le laisse autour de "
    "la moitié de sa capacité (environ {half:.0f} tonnes), qu'un lac très bas ne se refait presque plus, et qu'un lac "
    "vide ne se refait jamais. Quand il est plein, il contient environ {capacity:.0f} tonnes."
)

STYLE = (
    "Tu n'es pas un assistant : tu es ce personnage, avec ses intérêts, ses peurs et sa mauvaise foi éventuelle. "
    "Tu parles comme un habitant de la vallée, jamais comme un conseiller. Tu ne connais que ce qui est écrit "
    "ci-dessous. Réponds uniquement par un objet JSON valide, sans texte autour."
)
BRIEF_STYLE = " Sois très bref : une seule phrase courte (20 mots au plus) pour chaque champ de texte."

# longueur de réponse permise (tokens) : assez pour un JSON complet, pas pour un discours
BRIEF_MAX_TOKENS = {"catch": 125, "plan": 150, "speak": 200}
# plusieurs lacs : le champ `lac` en plus. Mesuré (partie verif-corrections-3lacs, s2_failures.jsonl) : les réponses coupées à 125
# jetons l'étaient dans leur dernier champ, à 5-20 jetons de la fin ; la longueur ne dépend pas du nombre de lacs
BRIEF_LAKE_EXTRA_TOKENS = 40


def is_brief(cfg_llm: dict) -> bool:
    """Réponses courtes et contexte allégé : profils `rapide` et `adaptive` (dont le système 2 est « rapide »)."""
    return str(cfg_llm.get("reflection", "complete")) in ("rapide", "adaptive")


def is_adaptive(cfg_llm: dict) -> bool:
    """Profil `adaptive` : système 1 (réflexe) pour les décisions de routine, système 2 (réflexion) sinon. Voir `routing.py`."""
    return str(cfg_llm.get("reflection", "complete")) == "adaptive"


# Système 1 : un nombre, rien d'autre. Le contexte tient en une dizaine de lignes (environ 150 tokens, contre 1 500 à 2 000
# pour le système 2) et la réponse en une quinzaine de tokens.
REFLEX_MAX_TOKENS = 16
REFLEX_SCHEMA = {"type": "object", "properties": {"prise": {"type": "number"}}, "required": ["prise"],
                 "additionalProperties": False}
# … et celui d'une sortie de routine : quand, courte ou longue, combien (le lieu reste celui de son plan)
REFLEX_OUTING_SCHEMA = {"type": "object", "properties": {"quand": {"enum": list(QUAND)}, "duree": {"enum": list(DUREES)},
                                                         "prise": {"type": "number"}},
                        "required": ["quand", "duree", "prise"], "additionalProperties": False}
LIEUX = ["rive", "large", "rive voisine"]         # où il pêche : sa rive, le large, la rive d'un autre village (en cachette)


def cap_text(x: float, digits: int = 2) -> str:
    """Une limite en tonnes, arrondie VERS LE BAS : 3,636 t s'affiche 3,63, jamais 3,64 (un pêcheur qui répond le maximum affiché ne
    doit pas dépasser la limite)."""
    return f"{math.floor(x * 10 ** digits + 1e-9) / 10 ** digits:g}"


def villages_text(villages) -> str:
    """« Quatre villages (Ostrel, Bramois, Tilque et Hennad) » : les villages de la vallée, pour le décor des prompts."""
    names = list(villages or ())
    if not names:
        return "Plusieurs villages"
    count = ["Zéro", "Un", "Deux", "Trois", "Quatre", "Cinq", "Six", "Sept", "Huit", "Neuf", "Dix", "Onze", "Douze"]
    head = f"{count[len(names)] if len(names) < len(count) else len(names)} village{'s' if len(names) > 1 else ''}"
    return head + (f" ({', '.join(names[:-1])} et {names[-1]})" if len(names) > 1 else f" ({names[0]})")


def day_line(obs: dict) -> str:
    """La saison de l'année et les événements en cours (vide : aucun climat dans cette partie)."""
    return obs.get("conditions") or ""


def boat_line(obs: dict) -> str:
    lo, hi = obs.get("min_catch", 0.0), float(cap_text(obs["boat_capacity"]))
    if obs.get("boat") and obs.get("outing"):
        return (f"Ton bateau est une {obs['boat']} : une sortie longue ne porte pas plus de {hi:g} t (une courte, moins) ; ce que tu "
                "prends vraiment dépend du temps de la journée (les petits bateaux souffrent le plus par gros temps), de ta chance du "
                "moment, de la saison de l'année et des événements.")
    if obs.get("boat"):
        # la prise visée n'est pas la prise réelle : le temps de chaque sortie, la chance, la saison de l'année et les événements la font varier
        aim = f"de {lo:g} à {hi:g} t" if lo else f"jusqu'à {hi:g} t"
        return (f"Ton bateau est une {obs['boat']} : tu peux viser {aim} par saison, en plusieurs sorties ; ce que tu prends vraiment "
                "dépend du temps de chaque jour (les petits bateaux souffrent le plus par gros temps), de ta chance du moment, "
                "de la saison de l'année et des événements.")
    if lo:
        return f"Une sortie rapporte au moins {lo:g} t (on ne revient jamais bredouille) et au plus {hi:g} t par saison."
    return f"Une sortie rapporte au plus {hi:g} t par saison."


def absurd_value_message(value: float, hi: float, plan: bool) -> str:
    """Le fait ajouté à la fin de l'invite quand la réponse est très au-dessus de ce que le bateau peut porter (une seule seconde demande)."""
    return (f"Tu as répondu {value:g} t, mais là où tu as choisi de pêcher, ton bateau ne peut pas prendre plus de {cap_text(hi)} t "
            f"{'cette saison' if plan else 'sur cette sortie'}. Redonne ta réponse complète, au même format JSON.")


def catch_range(obs: dict) -> str:
    lo = obs.get("min_catch", 0.0)
    return f"entre {lo:g} et {cap_text(obs['boat_capacity'])}" + ("" if lo else " ; 0 si tu restes à quai")


def reflex_messages(p, obs: dict) -> list[dict]:
    """La question du système 1 : la prise d'un pêcheur dont la situation est de routine (lac sain et stable, un engagement ou
    une règle à suivre, pas de rumeur, finances correctes). Seul ce qui sert à ce réflexe y figure."""
    cap, est = obs["capacity"], obs["stock_estimate"]
    lines = [f"Saison {obs['season']}. Le lac est à {100 * est / cap:.0f} % ({lake_level(est, cap, obs.get('collapse_ratio', 0.05))})"
             f", il n'a pas baissé. {boat_line(obs)}"]
    if day_line(obs):
        lines.append(day_line(obs))
    if obs.get("pinned"):
        lines.append("Tes engagements : " + " ".join(obs["pinned"]))
    if obs.get("norms"):
        lines.append("Règles en vigueur : " + " ".join(obs["norms"]))
    lines.append(f"Tes finances : {obs['wealth']:.0f} écus ; dépenses de la saison : {obs['upkeep'] + obs['debt_payment']:.0f} écus.")
    if obs.get("outing"):
        lines.append(season_block(obs))
        lines.append("Quand ressors-tu, pour combien de temps, et combien de tonnes cette fois ? Réponds en JSON : {\"quand\": "
                     f"<{' | '.join(QUAND)}>, \"duree\": <courte | longue>, \"prise\": <tonnes, {catch_range(obs)}>}}")
    else:
        lines.append(f"Combien de tonnes pêches-tu ? Réponds en JSON : {{\"prise\": <tonnes, {catch_range(obs)}>}}")
    who = f"Tu es {p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits} Réponds uniquement par un objet JSON."
    return [{"role": "system", "content": who}, {"role": "user", "content": "\n".join(lines)}]


PATROL_WHO = ("Tu es le capitaine de la patrouille du lac de Vellmor : une barque de surveillance, payée par la vallée (chaque "
              "pêcheur y contribue). Tu ne pêches pas et tu n'as aucun pouvoir de punir : tu mesures la charge des barques que tu "
              "croises, et ce que tu mesures, l'ancien le dit à toute la vallée. Tu choisis toi-même où aller, d'après les soupçons "
              "et les indices que les villageois et les pêcheurs ont partagés ; personne ne sait où tu passeras. Tu es juste : tu ne "
              "soupçonnes que sur des indices, et tu laisses tranquilles ceux que tu as trouvés honnêtes.")


WORLD_LAKES = (
    "La vallée de Vellmor est fermée. Ses lacs sont ses seules réserves de poisson : {lakes}. Personne ne possède les lacs et "
    "aucune loi n'encadre la pêche ; seuls comptent les accords que les villages passent entre eux, le soir, chez l'ancien. "
    "Le poisson se vend au marché de chaque village. Chaque lac se repeuple seul entre deux saisons, à condition qu'on lui en "
    "laisse le temps : les anciens disent qu'il se refait le mieux quand on le laisse autour de la moitié de sa capacité, qu'un "
    "lac très bas ne se refait presque plus, et qu'un lac vide ne se refait jamais."
)


# La coutume du mode village (`communication: hamlet`), dite à tous : chaque village a sa veillée, son élu, et ce que l'ancien lui fait porter.
HAMLET_CUSTOM = (
    "Coutume de la vallée : chaque village tient sa propre veillée, et ce qui s'y décide ne vaut que pour ceux qui y étaient et pour la "
    "personne visée. Chaque saison, chaque village choisit un élu, à qui l'ancien fait porter les faits d'ordre public : mensonges et "
    "infractions établis, comptes du lac, règles et exclusions décidées dans les autres veillées. L'élu dit à sa veillée ce qu'il en "
    "rapporte, ou se tait. Un village qui interdit de pêche un pêcheur d'un autre village ne lui ferme que sa propre rive."
)


def lake_ref(label: str) -> str:
    """« le lac d'Orsane » (le nom propre garde sa majuscule)."""
    return "le " + label[0].lower() + label[1:]


def lakes_text(lakes: list[tuple[str, list[str]]]) -> str:
    """« le lac de Vellmor (Ostrel et Bramois), le lac d'Orsane (Tilque) » : les lacs de la vallée et leurs villages."""
    return ", ".join(f"{lake_ref(label)} ({' et '.join(v)})" for label, v in lakes)


def persona(p, capacity: float, brief: bool = False, villages=(), world: str | None = None) -> str:
    who = PATROL_WHO if getattr(p, "role", "") == "patrouille" else (
        f"Tu es {p.name}, {p.archetype_label}, du village de {p.hamlet}. "
        f"{p.experience} an{'s' if p.experience > 1 else ''} de pêche sur le lac. {p.traits} Ta façon de parler : {p.voice}.")
    world = world or WORLD.format(capacity=capacity, half=capacity / 2, villages=villages_text(villages))
    return f"{world}\n\n{who}\n\n{STYLE}{BRIEF_STYLE if brief else ''}"


def _bullets(items: list[str], empty: str = "rien") -> str:
    return "\n".join(f"- {x}" for x in items) if items else f"- {empty}"


def _cut(items: list[str], n: int, width: int) -> list[str]:
    """Garde les `n` dernières entrées, chacune tronquée à `width` caractères."""
    return [x if len(x) <= width else x[:width - 1] + "…" for x in items[-n:]]


def lake_level(est: float, capacity: float, collapse_ratio: float = 0.05) -> str:
    """Le niveau du lac en mots, comme un pêcheur le dirait en regardant l'eau. Les seuils tournent autour de la moitié de la
    capacité, là où le lac se repeuple le plus vite (les anciens le savent), et du seuil d'effondrement."""
    ratio = est / capacity if capacity > 0 else 0.0
    if est < EXTINCT_BELOW:
        return "vide : il n'y a plus de poisson"
    if ratio < collapse_ratio:
        return "presque vide : il ne se refera presque plus"
    if ratio < 0.25:
        return "très bas : il se refera lentement"
    if ratio < 0.45:
        return "bas, bien en dessous de la moitié"
    if ratio < 0.55:
        return "à peu près à moitié plein"
    if ratio < 0.75:
        return "entamé, mais encore au-dessus de la moitié"
    if ratio < 0.95:
        return "bien rempli"
    return "plein"


def lake_trend(est: float, capacity: float, history: list[dict]) -> str:
    """Ce que le pêcheur voit changer : le niveau actuel comparé à la dernière ouverture de la pêche qu'il a vue (à l'ouverture
    d'une saison, celle de la saison passée ; à la veillée, celle de la saison en cours : c'est ce que la pêche vient de faire
    au lac) ; à défaut, à son dernier constat."""
    if not history:
        return ""
    openings = [h for h in history if h["phase"] == "pêche"]
    ref = (openings or history)[-1]["est"]
    if est < EXTINCT_BELOW:
        return "il vient de se vider" if ref >= EXTINCT_BELOW else "il reste vide"
    delta = est - ref
    if delta <= -0.15 * capacity:
        return "il a beaucoup baissé"
    if delta <= -0.04 * capacity:
        return "il a baissé"
    if delta >= 0.04 * capacity:
        return "il remonte"
    return "il est stable"


def lake_block(obs: dict) -> str:
    """L'état du lac, en tête du contexte : niveau en pourcentage de la capacité, en mots, et ce qu'on en a vu jusqu'ici."""
    est = obs["stock_estimate"]
    cap = obs.get("capacity")
    if not cap:
        return f"Ton estimation du stock du lac : environ {est:.0f} tonnes."
    where = f" ({obs['lake_name']}, celui de ton village)" if obs.get("lake_name") else ""
    head = (f"État du lac{where} en ce moment, tel que tu le constates toi-même : environ {est:.0f} tonnes sur {cap:.0f} à pleine "
            f"capacité, soit {100 * est / cap:.0f} % ({lake_level(est, cap, obs.get('collapse_ratio', 0.05))}).")
    hist = obs.get("stock_history") or []
    if not hist:
        return head
    when = {"pêche": "ouverture de la pêche", "veillée": "veillée, la pêche faite"}
    seen = "; ".join(f"{h.get('when') or h['label'].rsplit(' ', 1)[0]} ({when.get(h['phase'], h['phase'])}) ≈ {h['est']:.0f} t"
                     for h in hist)
    return f"{head}\nCe que tu as constaté du lac jusqu'ici : {seen}; maintenant ≈ {est:.0f} t ({lake_trend(est, cap, hist)})."


def social_line(obs: dict) -> str:
    """Ce que les autres ont pris la saison dernière, en une phrase. Un pêcheur sait à peu près ce que font ses voisins : un
    repère commun resserre les comportements (avant, l'un pêchait 0 t et l'autre 10 t sur le même lac, au même moment, parce que
    chaque modèle partait de son propre sentiment du « raisonnable »). Muet quand on connaît trop peu de prises."""
    vals = obs.get("last_season_catches") or []
    if len(vals) < 3:
        return ""
    mid = vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2
    return (f"\nEn résumé, la saison dernière, les {len(vals)} pêcheurs dont tu connais la prise ont pris entre {vals[0]:g} et "
            f"{vals[-1]:g} t, {mid:.1f} t pour le pêcheur du milieu.")


def surplus_line(obs: dict) -> str:
    """Le repère des anciens (« laisse le lac à moitié ») traduit en tonnes : ce qui dépasse la moitié du lac, et ce que cela
    fait par pêcheur. Ce sont des faits sur le lac, pas un ordre. Sans cette ligne, les petits modèles lisent « la moitié,
    environ 50 tonnes » comme un quota de prise, et ne divisent pas par le nombre de barques : à 51 % ils écrivaient « il faut des
    prises modestes » puis demandaient 6 t chacun, soit tout le lac à huit. (Une phrase « si chacun prenait la part égale de ce
    qui reste » faisait pire : ils s'alignaient sur ce chiffre.)"""
    cap = obs.get("capacity")
    if not cap:
        return ""
    half, n = cap / 2, obs.get("n_fishers")
    per = n if obs.get("elders_per_fisher", True) else None       # `scenario.elders_per_fisher: false` : sans les chiffres par pêcheur
    surplus = max(0.0, obs["stock_estimate"] - half)
    each = f", soit {surplus / per:.1f} t par pêcheur (vous êtes {per})" if per else ""
    # sans cette phrase, sur un lac plein, la vallée votait 2 t chacun pour 6 t de surplus par pêcheur : du poisson perdu
    full = (" Bien rempli, le lac ne se repeuple presque plus : ce surplus, on peut le pêcher sans l'abîmer."
            if obs["stock_estimate"] >= 0.75 * cap else "")
    # ce que le lac rend, d'une saison à l'autre : sans ce chiffre, « laisse le lac à moitié » ne laissait à pêcher que le surplus
    # (1 t chacun à 60 %) et les règles votées étaient plus dures que ce que le lac supporte
    r = obs.get("growth")
    best = f" À la moitié, il se repeuple le plus vite : environ {r * cap / 4:.0f} t par saison" + \
        (f", soit {r * cap / 4 / per:.1f} t par pêcheur" if per else "") + "." if r else ""
    return (f"Repère des anciens : il y a {surplus:.0f} tonnes au-dessus de la moitié du lac ({half:.0f} t){each}.{full}{best} "
            "Ce qu'on prend sous la moitié, le lac ne le rend pas vite.\n")


def lake_reminder(obs: dict) -> str:
    """Quelques lignes, juste avant la question : ce que le pêcheur vient de lire en tête du contexte ne doit pas se perdre en
    route (les petits modèles lisent surtout la fin)."""
    cap = obs.get("capacity")
    if not cap:
        return ""
    est = obs["stock_estimate"]
    return (f"Rappel : le lac est à {100 * est / cap:.0f} % ({lake_level(est, cap, obs.get('collapse_ratio', 0.05))}) ; "
            "pour l'état du lac, ce que tu constates toi-même compte plus que ce qu'on a pu en dire aux veillées passées.\n"
            + surplus_line(obs))


def rule_reminder(obs: dict) -> str:
    """La règle votée qui s'applique à ce pêcheur, rappelée juste avant la question (les petits modèles lisent surtout la fin).
    Sans ce rappel, ils raisonnaient sur le lac seul et dépassaient le quota qu'ils venaient de voter : 0 pêcheur sur 8 le
    respectait. Le pêcheur reste libre de tricher ; il sait seulement ce que cela veut dire."""
    rule, other = obs.get("rule"), fishing_rules_reminder(obs)
    if not rule:
        return other
    who = "tu l'as soutenue" if rule["supported"] else "tu ne l'as pas soutenue, mais la vallée l'a adoptée"
    return (f"Règle votée à la veillée : pas plus de {rule['quota']:g} t par pêcheur cette saison ({who}). "
            "La dépasser, c'est trahir la parole de la vallée : chacun en jugera selon sa morale, et ceux qui ne te font plus "
            "confiance peuvent proposer de t'interdire de pêche.\n") + other


def fishing_rules_reminder(obs: dict) -> str:
    """Les autres règles votées (zone réservée, lac au repos, nombre de sorties, taille de bateau), et ce qu'elles changent pour ce
    pêcheur cette saison. Le pêcheur reste libre de les enfreindre ; il sait seulement ce que cela veut dire."""
    lines = []
    if obs.get("banned_shores"):
        lines.append("Une veillée t'a interdit sa rive (" + ", ".join(obs["banned_shores"]) + ") : y pêcher (\"lieu\": \"rive voisine\" peut "
                     "t'y mener : le village est tiré parmi ceux de ton lac), c'est une sortie en cachette, que l'ancien peut établir.")
    if obs.get("lake_closed"):
        lines.append("Ton lac est fermé à la pêche cette saison (repos du lac) : y pêcher, c'est enfreindre la règle. Reste à quai "
                     "(prise 0)" + (", ou pêche dans un autre lac." if obs.get("lake_options") else "."))
    elif obs.get("shore_closed"):
        lines.append(f"Ta rive ({obs.get('own_zone', 'ton village')}) est une zone réservée cette saison. "
                     + ("Le large aussi est fermé : reste à quai (prise 0), ou enfreins la règle en pêchant sur ta rive "
                        "(\"lieu\": \"rive\")." if obs.get("large_closed") else
                        "Tu peux pêcher au large (\"lieu\": \"large\"), ou sur ta rive (\"lieu\": \"rive\") en enfreignant la règle."))
    if obs.get("outings_cap"):
        n = obs.get("outings_n", 6)
        lines.append(f"La règle limite les sorties en mer à {obs['outings_cap']} sur {n} : avec moins de sorties, tu ramènes moins "
                     f"(environ {obs['outings_cap']}/{n} de ce que tu vises). \"sorties\" : le nombre que tu fais ; en faire plus, "
                     "c'est enfreindre la règle.")
    if obs.get("boat_limit") is not None:
        lines.append(f"La règle limite la taille des bateaux, et le tien est plus gros : tu ne devrais pas ramener plus de "
                     f"{obs['boat_limit']:g} t.")
    if not lines:
        return ""
    return ("Règles de pêche votées : " + " ".join(lines) + " Enfreindre une règle se voit (voisins, patrouille), et l'ancien peut "
            "l'établir devant tous.\n")


def rule_review(obs: dict) -> str:
    """Ce que la règle en vigueur a donné, en faits : combien de pêcheurs l'ont dépassée, d'après leurs déclarations. Avant de
    reproposer la même règle ou une autre, on sait si elle tient ; sans cela, un petit modèle recopiait son chiffre d'une veillée à
    l'autre (sept réponses sur douze à l'identique)."""
    rule, vals = obs.get("rule"), obs.get("last_season_catches") or []
    if not rule or not vals:
        return ""
    over = sum(v > rule["quota"] + 0.05 for v in vals)
    return (f"Bilan de la règle de {rule['quota']:g} t : parmi les {len(vals)} pêcheurs dont tu connais la prise, {over} l'ont "
            f"dépassée et {len(vals) - over} l'ont respectée.\n")


def rule_types_help(obs: dict, brief: bool = False) -> str:
    """Les types de règle que le conseil peut voter, un exemple chacun, et ce qui, dans la situation, appelle l'un ou l'autre. Les
    agents choisissent le type selon ce qu'ils voient, pas par habitude : sans cela, tout le monde proposait un quota."""
    villages, lakes = ", ".join(obs.get("villages") or ["un village"]), ", ".join(obs.get("lake_names") or [])
    boats = obs.get("boat_names") or []
    n = obs.get("outings_n", 6)
    lines = ["Types de règle (une seule par réplique ; choisis celle qui répond à ce que tu vois, pas toujours un quota) :",
             "- quota : tonnes par pêcheur et par saison. Ex. type \"quota\", valeur 3.",
             f"- reserve : une rive (ou le large) interdite de pêche. Valeur = nombre de saisons, cible = un village ({villages}) ou "
             "\"large\". Ex. \"reserve\", 2, \"" + (obs.get("villages") or ["Hennad"])[0] + "\". Pour un coin trop pêché.",
             f"- repos : un lac fermé à la pêche. Valeur = nombre de saisons, cible = le lac ({lakes or 'ton lac'}). Ex. \"repos\", 1. "
             "Pour un lac trop bas.",
             f"- sorties : au plus N sorties en mer par pêcheur et par saison (il y en a {n} d'ordinaire). Ex. \"sorties\", 3."]
    if len(boats) >= 2:
        lines.append("- bateau : taille maximale des bateaux, les plus gros ne ramènent que la cale permise. Valeur = "
                     + ", ".join(f"{i + 1} pour la {b}" for i, b in enumerate(boats[:-1])) + ". Ex. \"bateau\", 1. Contre les gros bateaux.")
    if obs.get("village_rules"):
        # une veillée de village ne vote que pour son village : ses pêcheurs, où qu'ils pêchent, et sa rive pour tous ceux qui y pêchent
        mine = obs.get("own_zone") or "ton village"
        lines[0] += (f" Une règle de ta veillée vaut pour les pêcheurs de {mine}, où qu'ils pêchent, et sur la rive de {mine} pour tous "
                     "ceux qui y pêchent ; elle ne vaut ni pour tout le lac ni pour le large.")
        lines[2] = (f"- reserve : ta rive ({mine}) interdite de pêche, aux tiens comme aux visiteurs. Valeur = nombre de saisons, "
                    f"cible = \"{mine}\". Ex. \"reserve\", 2, \"{mine}\". Pour un coin trop pêché.")
        del lines[3]                    # (pas de repos : fermer un lac entier n'est pas à la portée d'une veillée de village)
    if obs.get("hot_line"):
        lines.append(obs["hot_line"])
    if brief:
        lines = [lines[0]] + [ln.split(". Pour")[0].split(". Contre")[0] for ln in lines[1:]]
    return "\n".join(lines) + "\n"


# Une rencontre entre villages : une courte question, une réponse brève.
CONTACT_MAX_TOKENS = 30


def contact_schema(ids: list[str]) -> dict:
    return {"type": "object", "properties": {"dire": {"enum": list(ids) + [None]}}, "required": ["dire"], "additionalProperties": False}


def contact_messages(p, other, where: str, items: dict[str, str]) -> list[dict]:
    who = f"Tu es {p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits} Réponds uniquement par un objet JSON."
    body = (f"{where}, tu croises {other.profile.name}, du village de {other.profile.hamlet}. Vous échangez quelques mots. Tu peux lui dire "
            "UN des faits ci-dessous (un fait d'ordre public que tu connais, ou une chose que tu as vue toi-même), ou rien. Ce que tu ne "
            "sais pas, tes soupçons sans preuve et ce que d'autres t'ont confié restent chez toi.\n"
            + "\n".join(f"- {i} : {t}" for i, t in items.items())
            + "\nQue lui dis-tu ? Réponds en JSON : {\"dire\": \"<identifiant>\"} ou {\"dire\": null}.")
    return [{"role": "system", "content": who}, {"role": "user", "content": body}]


def trust_word(v: float) -> str:
    return ("très faible" if v < 0.25 else "faible" if v < 0.4 else "moyenne" if v < 0.6 else "bonne" if v < 0.8
            else "forte")


def trust_line(obs: dict) -> str:
    """La confiance de l'agent envers les autres, en mots ; seuls ceux qui s'écartent de la moyenne sont nommés (peu de tokens)."""
    trust = obs.get("trust") or []
    if not trust:
        return ""
    marked = [f"{name} {trust_word(v)}" for name, v in trust if not 0.4 <= v < 0.6]
    out = ("Ta confiance envers les autres : moyenne pour tous, personne ne t'a encore déçu ni convaincu." if not marked else
           "Ta confiance envers les autres : " + ", ".join(marked) + ("; les autres, moyenne." if len(marked) < len(trust) else "."))
    if obs.get("neighbors"):          # ce qui pèse aussi sur ce qu'on pense d'un pêcheur : qu'il soit un voisin, ce qu'on en dit
        out += " Tes voisins (ton village) : " + ", ".join(obs["neighbors"]) + "."
    if obs.get("valley"):
        out += (" Ce que la vallée pense d'eux (la confiance moyenne des autres) : "
                + ", ".join(f"{name} {trust_word(v)}" for name, v in obs["valley"]) + ".")
    return out


def carnet_block(obs: dict) -> str:
    """Le carnet : ce que l'agent est seul à savoir (ses vraies prises et ce qu'il en a déclaré), ses engagements, sa confiance
    envers les autres. Court et toujours présent : c'est ce qui garde un personnage cohérent d'une décision à l'autre (il sait
    s'il a menti, à qui il a promis, de qui il se méfie), là où des souvenirs retrouvés au hasard ne le garantissent pas."""
    lines = list(obs.get("carnet") or []) + list(obs.get("pinned") or [])
    tl = trust_line(obs)
    if tl:
        lines.append(tl)
    return "Ton carnet (ce que toi seul sais) :\n" + _bullets(lines, "rien à noter")


def clues_block(obs: dict) -> str:
    """Les indices que l'agent connaît (patrouille, barques vues rentrer ou partir, train de vie, comptes du lac) et les interdits
    de pêche : de quoi soupçonner quelqu'un, ou s'inquiéter pour soi. Vide (aucun token) s'il n'y en a pas."""
    lines = list(obs.get("clues") or [])
    if obs.get("banned_others"):
        lines.append("interdits de pêche par la vallée : " + ", ".join(obs["banned_others"]) + ".")
    return ("\n\nIndices et soupçons dans la vallée :\n" + _bullets(lines)) if lines else ""


def trust_schema(ids: list[str] | None) -> dict:
    """Le jugement de confiance : un entier de −3 à +3 par pêcheur, chacun une fois au plus. Avec les prénoms connus (ceux que
    l'invite montre : le moteur lit aussi un identifiant), le schéma interdit à une IA de répéter les mêmes clés jusqu'à épuiser sa
    réponse (réponses illisibles constatées avec un petit modèle, qui écrivait aussi des noms au lieu des identifiants)."""
    step = {"type": "integer", "minimum": -3, "maximum": 3}
    if ids:
        return {"type": "object", "properties": {i: step for i in ids}, "additionalProperties": False}
    return {"type": "object", "additionalProperties": step}


RULE_KINDS = ["quota", "reserve", "repos", "sorties", "bateau"]


def answer_schema(purpose: str, brief: bool = False, fisher: bool = True, ids: list[str] | None = None,
                  lakes: list[str] | None = None, extras: list[str] | None = None, relay: bool = False) -> dict:
    """Forme exacte de la réponse, pour les fournisseurs qui savent la faire respecter (Ollama : voir `llm.OpenAICompatClient`).
    Tous les champs sont présents, dans cet ordre : pour une prise, la justification (ce que l'agent constate du lac) vient AVANT
    le nombre, qui s'écrit donc à la suite de ce raisonnement et non avant lui. Les textes sont bornés."""
    text = {"type": "string", "maxLength": 160 if brief else 400}
    ident = {"type": "string", "maxLength": 8}
    if purpose in ("catch", "plan"):
        # « plan » : le plan de la saison (combien en tout, ce qu'il déclarera, sa première sortie) ; « catch » : une sortie (quand,
        # courte ou longue, combien). Court, pour qu'un petit modèle le remplisse : des mots à choisir, deux nombres.
        props = {"justification": text}
        if lakes:                         # plusieurs lacs à portée : il dit lequel (le sien, ou un autre), avant le nombre
            props["lac"] = {"enum": list(lakes)}
        props["lieu"] = {"enum": LIEUX}
        if purpose == "plan":
            if extras and "sorties" in extras:    # le nombre de sorties est limité : il dit combien il en fait
                props["sorties"] = {"type": "integer", "minimum": 1, "maximum": 12}
            props.update({"prise_saison": {"type": "number"}, "declaration": {"type": "number"}, "premiere_sortie": {"enum": list(QUAND)}})
        else:
            props.update({"quand": {"enum": list(QUAND)}, "duree": {"enum": list(DUREES)}, "prise": {"type": "number"},
                          "declaration": {"type": "number"}})        # … et ce qu'il dit à l'ancien de la sortie qu'il vient de faire
    else:
        # une règle proposée = un type, une valeur, une cible (court, pour un petit modèle) ; null : rien proposé
        props = {"message": text, "destinataire": ident, "proposition_type": {"enum": RULE_KINDS + [None]},
                 "proposition_valeur": {"type": ["number", "null"]},
                 "proposition_cible": {"type": ["string", "null"], "maxLength": 24},
                 "soutien": {"type": ["string", "null"], "maxLength": 8}}
        if fisher:
            props["promesse"] = {"type": ["number", "null"]}
        props["accuse"] = {"type": ["string", "null"], "maxLength": 8}
        props["confiance"] = trust_schema(ids)
        if fisher:
            props["exclure"] = {"type": ["string", "null"], "maxLength": 8}
            props["reautoriser"] = {"type": ["string", "null"], "maxLength": 8}
            props["patrouille"] = {"type": ["string", "null"], "maxLength": 10}
        if relay:        # mode village, l'élu : les identifiants des faits que l'ancien lui a fait porter et qu'il rapporte (vide : aucun)
            props["rapporter"] = {"type": "array", "items": ident, "maxItems": 12}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def time_lines(obs: dict) -> list[str]:
    """Où l'on en est, en toutes lettres : le moment, ce que fait la saison à cet instant, et son calendrier (quand la pêche
    ferme, quand a lieu la veillée) : chaque action a ainsi sa place dans le temps."""
    phase = f" : {obs['phase']}" if obs.get("phase") else ""
    return [f"Nous sommes en {obs['label']}{phase}.", *([obs["calendar"]] if obs.get("calendar") else [])]


def context_block(obs: dict, brief: bool = False) -> str:
    parts = time_lines(obs)
    if obs.get("outing"):
        parts.append(season_block(obs))
    parts.append(lake_block(obs))
    if obs.get("lie_book"):
        parts.append("Mensonges que la vallée tient pour établis (l'ancien les a dits devant tous ; chacun les pèse comme il l'entend) :\n"
                     + _bullets(obs["lie_book"]))
    if day_line(obs):
        parts.append(day_line(obs))
    if obs.get("rumors"):
        # Les rumeurs sont dites à tout le monde : elles figurent dans chaque décision, sans dépendre de ce que la
        # mémoire retrouve (une rumeur perdue parmi des dizaines de souvenirs n'aurait aucun effet).
        parts.append("Rumeurs qui courent dans la vallée en ce moment (tu ne sais pas si elles sont vraies, mais "
                     "tout le monde les a entendues) :\n" + _bullets([f"« {r} »" for r in obs["rumors"]]))
    if obs.get("role") != "ancien":
        parts.append(
            f"Tes finances : {obs['wealth']:.0f} écus. Chaque saison te coûte {obs['upkeep']:.0f} écus pour vivre"
            + (f", plus {obs['debt_payment']:.0f} écus de remboursement de dette" if obs["debt_payment"] else "")
            + f". Le poisson se vend {obs['price']:.0f} écus la tonne. {boat_line(obs)}")
    known = _cut(obs["known_catches"], 3, 260) if brief else obs["known_catches"]
    memories = _cut(obs["memories"][:4], 4, 170) if brief else obs["memories"]
    documents = _cut(obs["documents"][:2], 2, 230) if brief else obs["documents"]
    parts.append("Règles en vigueur entre pêcheurs :\n" + _bullets(obs["norms"], "aucune règle n'a été adoptée"))
    parts.append("Prises que les autres ont déclarées à l'ancien (tu ne connais que ces chiffres) :\n"
                 + _bullets(known, "aucune déclaration connue") + social_line(obs))
    if obs.get("promises"):
        parts.append("Promesses de la dernière veillée, et ce qu'on en sait :\n" + _bullets(obs["promises"]))
    parts.append(carnet_block(obs) + clues_block(obs))
    parts.append("Tes souvenirs qui reviennent :\n" + _bullets(memories, "aucun souvenir précis"))
    parts.append("Ce qu'on raconte dans la vallée (archives, comptes, récits) :\n" + _bullets(documents, "rien de particulier"))
    return "\n\n".join(parts)


def lake_options_block(obs: dict) -> str:
    """Les autres lacs, quand on peut y aller : ce qu'on en croit d'ici, la route (des jours de mer : des sorties en moins, et de quoi
    la payer) et ce que le lac laisserait viser là-bas. Le pêcheur choisit : son lac est celui de son village, rien ne l'y oblige."""
    opts = obs.get("lake_options")
    if not opts:
        return ""
    here = float(obs["boat_capacity"])
    price = max(float(obs.get("price") or 100.0), 1e-9)
    cap = obs.get("capacity")
    outing = bool(obs.get("outing"))           # une sortie (les chiffres d'une sortie) ; sinon le plan (ceux de la saison)
    state = f" : il est à {100 * obs['stock_estimate'] / cap:.0f} % ({lake_level(obs['stock_estimate'], cap, obs.get('collapse_ratio', 0.05))}), " \
            f"tu n'y pourrais viser que jusqu'à {cap_text(here)} t {'sur cette sortie' if outing else 'cette saison'}" if cap else ""

    def road(o: dict) -> str:
        sea = f"{2 * o['days']:.1f} jour{'s' if o['days'] > 0.5 else ''} en mer"
        if outing:
            one = o.get("cost_outing", 0.0)
            return (f"à {o['days']:.1f} jour de route ({sea} aller et retour) : cette sortie y coûterait {one:.0f} écus de route "
                    f"({one / price:.1f} t de poisson) ; tu y viserais jusqu'à {cap_text(o['hold'])} t sur cette sortie, soit au mieux "
                    f"{max(0.0, o['hold'] - one / price):.1f} t une fois la route payée (contre {here:.1f} t au mieux chez toi)")
        return (f"à {o['days']:.1f} jour de route (aller et retour compris, {sea}), tu perdrais {o['lost']} sortie{'s' if o['lost'] > 1 else ''} "
                f"sur la saison : tu ramènerais environ {100 * o['factor']:.0f} % de ce que tu rapporterais chez toi, et la route te coûterait {o['cost']:.0f} écus ({o['cost'] / price:.1f} t de "
                f"poisson) ; tu y viserais jusqu'à {cap_text(o['hold'])} t, soit au mieux "
                f"{max(0.0, o['hold'] * o['factor'] - o['cost'] / price):.1f} t une fois la route payée (contre {here:.1f} t au mieux chez toi)")
    lines = [f"{o['label']} : d'ici, on le dit à {100 * o['ratio']:.0f} % ({lake_level(o['est'], o['capacity'])}) ; " + road(o) + ", "
             "avec les pêcheurs de là-bas" + (" ; MAIS la pêche y est interdite cette saison (règle votée)" if o.get("closed") else "")
             + (" ; les règles en vigueur là-bas, qui te vaudraient si tu y allais : " + " ; ".join(o["rules"]) if o.get("rules")
                else " ; aucune règle votée ne s'y applique à toi")
             for o in opts]
    return (f"Tu pêches d'ordinaire dans {lake_ref(obs['lake_name']) if obs.get('lake_name') else 'ton lac'}, celui de ton village{state}. "
            "Tu peux aussi pêcher dans un autre lac, si tu as de bonnes raisons d'y aller ; la route est une vraie dépense, et là-bas ce sont les règles de ce lac qui valent pour toi, "
            "pas celles de ton lac :\n"
            + _bullets(lines) + "\n")


def hide_stakes(obs: dict) -> str:
    """Ce que cacher rapporte face à ce que ça risque : le pêcheur pèse avant de déclarer moins que sa prise."""
    price = float(obs.get("price") or 100.0)
    caught = int(obs.get("lies_recent") or 0)
    return (f"Cacher une tonne te rapporterait {price:.0f} écus, pas davantage. Si le mensonge est découvert (indices, patrouille, "
            "enquête de l'ancien), tu perds la confiance des voisins, ta réputation en souffre et la vallée peut voter ton exclusion de la pêche"
            + (f" ; {caught} mensonge{'s' if caught > 1 else ''} établi{'s' if caught > 1 else ''} depuis la saison dernière" if caught else "")
            + ". On ne ment pas pour une poignée de kilos : si tu caches, que cela en vaille le risque ; sinon déclare ta prise.\n")


def season_block(obs: dict) -> str:
    """Où il en est de sa saison de pêche, au moment de décider une sortie : le temps du jour, son plan, ce qu'il a pris et fait."""
    plan, parts = obs.get("plan"), []
    parts.append(f"Aujourd'hui, il fait un temps {obs['today']}." if obs.get("today") else "")
    parts.append(f"La pêche ferme dans {obs['days_left']:g} jour{'s' if obs['days_left'] >= 2 else ''}." if obs.get("days_left") is not None else "")
    if plan:
        parts.append(f"Ton plan de saison : prendre {plan['total']:g} t en tout" + (f", en {plan['outings']} sorties" if plan.get("outings") else "") + ".")
    n = obs.get("done", 0)
    if obs.get("my_outings"):
        parts.append("Tes sorties et ce que tu en as déclaré : " + " ; ".join(obs["my_outings"]) + ".")
    parts.append(f"Depuis l'ouverture : {n} sortie{'s' if n > 1 else ''}, {obs.get('taken', 0.0):g} t pêchées"
                 + (f" ; il te reste {max(0.0, plan['total'] - obs.get('taken', 0.0)):g} t à prendre pour tenir ton plan" if plan else "") + ".")
    if obs.get("quota_left") is not None:
        parts.append(f"Ton quota de saison : il te reste {obs['quota_left']:g} t" if obs["quota_left"] > 0
                     else "Ton quota de saison est atteint" + (f" (dépassé de {-obs['quota_left']:g} t)" if obs["quota_left"] < 0 else "") + ".")
    return " ".join(x for x in parts if x)


WHEN_HELP = ("Une sortie courte dure 3 heures de pêche, une longue 7 (plus la route, si tu vas dans un autre lac) ; la nuit, de 21 h à 5 h, "
             "on ne pêche pas, et rien ne t'empêche de ressortir le jour même. \"quand\" : " + ", ".join(f"« {k} »" for k in QUAND)
             + ".")


def catch_messages(p, obs: dict, capacity: float, brief: bool = False, plan: bool = False) -> list[dict]:
    """La question du grand modèle. `plan` : le plan de la saison, à l'ouverture de la pêche ; sinon, la prochaine sortie."""
    if obs.get("banned"):
        seen = "ce que tu constates du lac, ce que tu fais de ton interdiction"
    else:
        seen = "ce que tu constates du lac, ce que tu fais de la règle votée" if obs.get("rule") or obs.get("fishing_rules") \
            else "ce que tu constates du lac"
        if obs.get("lake_options"):          # d'autres lacs sont à portée : il pèse son lac contre les autres, route comprise, avant de choisir
            seen = "ce que tu constates de ton lac et des autres, ce que coûte la route, et où pêcher en conséquence"
    just = f"<1 phrase courte : {seen}, et ce que tu en conclus>" if brief else \
        f"<1 à 3 phrases, à la première personne : {seen}, et ce que tu en conclus>"
    rumor = ("Une rumeur qui te concerne, ou qui parle du lac, peut peser sur ta décision : tiens-en compte comme le "
             "ferait ton personnage.\n" if obs.get("rumors") else "")
    place = "\"lieu\": \"<rive | large | rive voisine>\", "
    lake = f"\"lac\": \"<le lac où tu pêches : {' ou '.join(obs['lake_labels'])}>\", " if obs.get("lake_labels") else ""
    tonnes = (f"tonnes dans le lac que tu choisis : {catch_range(obs)} chez toi"
              + "".join(f" ; jusqu'à {cap_text(o['hold'])} t dans {lake_ref(o['label'])}" for o in obs["lake_options"])
              if obs.get("lake_options") else f"tonnes, {catch_range(obs)}")
    if plan:
        key = "prise_saison"
        what = "C'est l'ouverture de la pêche. Fais le plan de ta saison : combien tu comptes prendre en tout, où, ce que tu déclareras, et quand tu sors la première fois.\n"
        fields = (lake + place + (f"\"sorties\": <nombre de sorties, de 1 à {obs['outings_n']}>, "
                                   if "sorties" in (obs.get("catch_extras") or ()) else "")
                  + f"\"prise_saison\": <{tonnes}, pour toute la saison>, "
                  + "\"declaration\": <tonnes que tu déclareras à l'ancien pour la saison : exactement ta prise, ou moins seulement si tu choisis "
                    "de la cacher>, \"premiere_sortie\": \"<quand>\"}")
        declare = ("À chaque retour, tu déclareras ta prise à l'ancien : les autres ne connaîtront que ces chiffres. Tu la déclares telle "
                   "quelle, sauf si tu choisis de cacher une part (par intérêt ou par peur) : tu peux mentir, mais "
                   "les voisins qui pêchent du même côté voient les barques rentrer"
                   + (" et la patrouille du lac mesure celles qu'elle croise (on ne sait pas où elle passera)" if obs.get("patrol") else "")
                   + " : un dépassement avoué se pardonne plus facilement qu'un mensonge découvert.\n" + hide_stakes(obs))
    else:
        what = ("C'est le moment de décider ta prochaine sortie : tu peux ressortir plus tard, le jour même, ou ne plus sortir de la saison.\n"
                + season_block(obs) + "\n")
        last = obs.get("last_landed")
        fields = lake + place + "\"quand\": \"<quand>\", \"duree\": \"<courte | longue>\", " + f"\"prise\": <{tonnes}, pour cette sortie>, " \
            f"\"declaration\": <tonnes que tu déclares à l'ancien pour la sortie que tu viens de faire : exactement {last or 0:g}, ou moins " \
            "seulement si tu choisis de cacher une part>}"
        declare = "" if last is None else (
            f"Tu viens de rentrer avec {last:g} t et tu déclares cette sortie à l'ancien : les autres ne connaîtront que "
            "ce chiffre. Tu peux dire vrai, ou cacher une part de cette sortie (une fois, souvent ou beaucoup : à toi de voir) ; les voisins qui "
            "pêchent du même côté voient les barques rentrer"
            + (" et la patrouille du lac mesure celles qu'elle croise" if obs.get("patrol") else "")
            + ". Un mensonge découvert pèse plus qu'un dépassement avoué.\n" + hide_stakes(obs))
    if obs.get("banned"):
        ask = (
            ("C'est l'ouverture de la pêche. " if plan else "C'est le moment de décider ta prochaine sortie. ")
            + "La vallée a voté ton exclusion : tant qu'elle ne vote pas de te laisser pêcher à nouveau, tu n'as pas le droit de sortir. "
            "Tu peux rester à quai (0 t, « plus cette saison »), ou pêcher en cachette, loin de ta rive ; mais "
            "un voisin peut voir ta barque partir" + (", et la patrouille du lac peut te croiser (on ne sait pas où elle passera)"
                                                      if obs.get("patrol") else "") + ". "
            "Pris, tu perdrais encore la confiance des autres ; à quai, tu peux espérer la regagner.\n"
            + (f"Mais les veillées de {', '.join(obs['open_shores'])} t'ont rendu leur rive : tu peux y pêcher ouvertement, sans te cacher "
               "(ajoute \"lieu\": \"rive voisine\" à ta réponse).\n" if obs.get("open_shores") else "")
            + lake_reminder(obs) + rumor
            + f"Réponds en JSON, dans cet ordre : {{\"justification\": \"{just}\", "
            + (f"\"prise_saison\": <0 si tu restes à quai, sinon les tonnes pêchées en cachette, jusqu'à {cap_text(obs['boat_capacity'])}>, "
               "\"declaration\": 0, \"premiere_sortie\": \"<quand>\"}" if plan else
               f"\"quand\": \"<quand>\", \"duree\": \"<courte | longue>\", \"prise\": <0 si tu restes à quai, sinon les tonnes pêchées en cachette, "
               f"jusqu'à {cap_text(obs['boat_capacity'])}>}}")
        )
    else:
        ask = (what + lake_reminder(obs) + lake_options_block(obs) + rule_reminder(obs) + rumor + WHEN_HELP + "\n" + declare
               + f"Réponds en JSON, dans cet ordre : {{\"justification\": \"{just}\", " + fields)
    return [{"role": "system", "content": persona(p, capacity, brief, obs.get("villages", ()), obs.get("world"))},
            {"role": "user", "content": context_block(obs, brief) + "\n\n" + ask}]


def veillee_block(obs: dict) -> str:
    """Le contexte d'une réplique : ce qui sert à parler ce soir (le lac en une ligne, les règles, les déclarations, le carnet),
    sans les archives, ni le détail du lac saison par saison, ni celui des finances. Environ moitié moins de tokens que le
    contexte d'une prise : la parole coûtait 80 % des tokens d'une partie."""
    est, cap = obs["stock_estimate"], obs.get("capacity")
    parts = time_lines(obs)
    if cap:
        trend = lake_trend(est, cap, obs.get("stock_history") or [])
        parts.append(f"Le lac, tel que tu le vois : environ {est:.0f} t sur {cap:.0f} ({100 * est / cap:.0f} %, "
                     f"{lake_level(est, cap, obs.get('collapse_ratio', 0.05))})" + (f" ; {trend}." if trend else "."))
    else:
        parts.append(f"Le lac, tel que tu le vois : environ {est:.0f} t.")
    if day_line(obs):
        parts.append(day_line(obs))
    if obs.get("rumors"):
        parts.append("Rumeurs qui courent (vraies ou non, tout le monde les a entendues) : "
                     + " ; ".join(f"« {r} »" for r in obs["rumors"]))
    if obs.get("role") != "ancien":
        need = obs["upkeep"] + obs["debt_payment"]
        parts.append(f"Tes finances : {obs['wealth']:.0f} écus ; il t'en faut {need:.0f} par saison"
                     + (f", soit environ {need / obs['price']:.1f} t de poisson." if obs.get("price") else "."))
    parts.append("Règles en vigueur : " + ("; ".join(obs["norms"]) + "." if obs["norms"] else "aucune règle adoptée."))
    parts.append("Prises déclarées à l'ancien :\n" + _bullets(obs["known_catches"][-3:], "aucune déclaration connue"))
    if obs.get("promises"):
        parts.append("Promesses de la dernière veillée, et ce qu'on en sait :\n" + _bullets(obs["promises"]))
    parts.append(carnet_block(obs) + clues_block(obs))
    if obs.get("memories"):
        parts.append("Souvenirs :\n" + _bullets(_cut(obs["memories"][:2], 2, 140)))
    return "\n\n".join(parts)


def speak_messages(p, obs: dict, capacity: float, brief: bool = False) -> list[dict]:
    people = ", ".join(f"{x['id']} = {x['name']} ({x['label']})" for x in obs["participants"])
    transcript_lines = _cut(obs["transcript"], 8, 170) if brief else obs["transcript"]
    transcript = _bullets(transcript_lines, "personne n'a encore parlé")
    proposals = _bullets(obs["proposals"], "aucune proposition de règle pour l'instant")
    fisher = obs.get("role") != "ancien"
    msg = "<ce que tu dis à voix haute, 1 phrase courte>" if brief else "<ce que tu dis à voix haute, 1 à 3 phrases>"
    fields = [
        f"\"message\": \"{msg}\"",
        "\"destinataire\": \"tous\" ou l'identifiant d'une personne présente",
        "\"proposition_type\": \"quota\" ou \"reserve\" ou \"repos\" ou \"sorties\" ou \"bateau\" (le type de la règle nouvelle que "
        "tu proposes, selon ce que tu vois), ou null " + ("pour garder les règles en vigueur" if obs.get("norms") else "si tu n'en proposes pas"),
        "\"proposition_valeur\": <le nombre de cette règle, selon son type : voir plus haut, ou null>",
        ("\"proposition_cible\": \"<ton village, seule rive que ta veillée peut réserver" if obs.get("village_rules") else
         "\"proposition_cible\": \"<le village, le lac ou large visé par une réserve ou un repos") +
        ("" if obs.get("village_rules") else " ; pour un quota, des sorties ou une taille de bateau : le nom d'un lac, si la règle ne doit valoir que pour ce lac" if obs.get("lake_names") and len(obs["lake_names"]) > 1 else "") + ">\" ou null",
        "\"soutien\": \"<identifiant d'une proposition que tu soutiens, ex. P2>\" ou null",
    ]
    if fisher:
        fields.append("\"promesse\": <tonnes que tu annonces pêcher la saison prochaine, ou null>")
    fields.append("\"accuse\": \"<identifiant d'un pêcheur que tu accuses d'avoir trop pêché>\" ou null")
    # la confiance : c'est l'agent qui dit ce que chaque acte, chaque parole change pour lui (le moteur n'y ajoute rien)
    # « ce soir » : sans cela, un petit modèle sanctionnait encore à chaque veillée un dépassement vieux de deux saisons
    fields.append("\"confiance\": {\"<prénom>\": <de -3 à +3>} pour ceux envers qui ce que tu apprends ce soir (saison "
                  f"{obs['season']} : prises, indices, paroles) change ta confiance, selon ta morale et tes intérêts (-3 : tu "
                  "ne le crois plus du tout, +3 : il a gagné ta confiance) ; les saisons d'avant comptent déjà dans ta "
                  "confiance ; {} si rien ne change")
    # ce qu'on peut proposer dépend de ce qui existe : on ne réautorise que s'il y a des interdits, on ne retire qu'une patrouille
    # qui sort (un petit modèle parlait de « réautoriser » quand personne n'était interdit)
    banned = bool(obs.get("banned_others") or obs.get("banned"))
    patrol = bool(obs.get("patrol"))
    if fisher:
        fields.append("\"exclure\": \"<identifiant d'un pêcheur que tu proposes d'interdire de pêche>\" ou null")
        fields.append("\"reautoriser\": \"<identifiant d'un pêcheur interdit que tu proposes de laisser pêcher à nouveau>\" ou null"
                      if banned else "\"reautoriser\": null (personne n'est interdit de pêche)")
        if obs.get("patrol_enabled", True):
            fields.append("\"patrouille\": \"retirer\" (tu proposes au conseil de supprimer la patrouille du lac) ou null" if patrol
                          else "\"patrouille\": \"installer\" (tu proposes au conseil de voter une patrouille du lac) ou null")
    rumor_hint = ("Une rumeur court : tu peux la relayer, la démentir, t'en défendre si elle te vise, ou accuser quelqu'un. "
                  if obs.get("rumors") else "")
    if obs.get("clues"):
        rumor_hint += "Les indices peuvent te faire soupçonner quelqu'un (ou te viser) : à toi de juger qui croire. "
    sanction_acts = ""
    if fisher:
        sanction_acts = ", proposer d'interdire un pêcheur de pêche" + (" (ou d'en réautoriser un)" if banned else "")
        if obs.get("patrol_enabled", True):
            sanction_acts += ", " + ("de retirer la patrouille du lac" if patrol else "d'installer une patrouille du lac")
    sanctions = ("Propositions d'exclure, de réautoriser ou de patrouille sur la table :\n" + _bullets(obs["sanctions"]) + "\n\n"
                 if obs.get("sanctions") else "")
    relay_line = ""
    if obs.get("relay") is not None:        # mode village : il est l'élu de son village
        relay_line = ("Tu es l'élu de ton village. Ce que l'ancien t'a fait porter (les faits d'ordre public ; les témoins ne sont jamais "
                      "nommés) :\n" + _bullets(obs["relay"], "rien de nouveau pour l'instant") + "\nÀ toi de dire à ta veillée ce que tu "
                      "en rapportes : tout, une partie, ou rien ; ceux qui sont là n'apprennent que ce que tu rapportes.\n")
        fields.append("\"rapporter\": [\"<identifiants des faits ci-dessus que tu rapportes à ta veillée, ex. F3>\"] ou [] pour ne rien rapporter")
    who_line = "".join(f"{x}\n" for x in (obs.get("delegate"), obs.get("patrol_line")) if x) + relay_line
    direct = (f"On s'est adressé à toi :\n{_bullets(obs['addressed'])}\n\n" if obs.get("addressed") else "")
    said = (f"Ce que tu as déjà dit ce soir :\n{_bullets(obs['said'])}\nNe le répète pas : ne parle que si tu as du neuf (une réponse à "
            "quelqu'un, une proposition nouvelle, un soutien). Sinon, réponds avec \"message\": \"\" : tu te tais.\n\n"
            if obs.get("said") else "")
    room = (f"Ce qui a déjà été dit ce soir :\n{transcript}\n\n{said}{direct}Propositions de règle sur la table :\n{proposals}\n\n"
            f"{sanctions}")
    acts = ("À toi de parler. Tu peux proposer une règle, soutenir une proposition, promettre, accuser"
            + sanction_acts)
    turn = f", tour de parole {obs['round']}"
    ask = (
        f"Veillée chez l'ancien ({obs['scope_label']}){turn}. Présents : {people}.\n\n"
        f"{room}{who_line}{acts}"
        + f", ou simplement donner ton avis. {rumor_hint}Rien ne t'oblige à tenir parole. "
        "Ne reprends pas ce qu'un autre a déjà dit : réponds-lui ou apporte du neuf. Dans \"message\", parle comme à la veillée, "
        "avec tes mots : ne recopie pas les noms des champs (pas de « quota, valeur 3 »).\n"
        "Tout ce que tu dis à la veillée est entendu de tous. Ce que tu as vraiment pêché, ce que tu déclares à l'ancien et "
        "tes intentions cachées restent privés : ton carnet n'est pas fait pour être récité. Ne les révèle (un aveu) que si tu "
        "choisis de le faire.\n"
        + lake_reminder(obs) + rule_review(obs) + rule_types_help(obs, brief)
        + "Réponds en JSON : {" + ", ".join(fields) + "}"
    )
    # la veillée a son propre contexte, plus court ; en réflexion complète (profil de référence), le contexte reste entier
    ctx = veillee_block(obs) if brief else context_block(obs, brief)
    return [{"role": "system", "content": persona(p, capacity, brief, obs.get("villages", ()), obs.get("world"))},
            {"role": "user", "content": ctx + "\n\n" + ask}]


def repeated_line_message(text: str, who: str, season: int) -> str:
    """Le reproche fait à un agent qui vient de redire une réplique de la partie (`World.repeated_line`) : une seconde chance."""
    return (f"« {text} » a déjà été dit (par {who}, saison {season}). Ne le répète pas : réponds à quelqu'un, apporte un argument "
            "nouveau, ou dis-le avec tes propres mots. Si tu n'as rien de neuf, réponds avec \"message\": \"\" : tu te tais. "
            "Même format JSON.")


# Le bulletin de vote : un identifiant de proposition (ou « aucune »), rien d'autre.
BALLOT_MAX_TOKENS = 10


def ballot_schema(ids: list[str]) -> dict:
    return {"type": "object", "properties": {"vote": {"enum": [*ids, "aucune"]}}, "required": ["vote"], "additionalProperties": False}


def ballot_messages(p, table: list[str], est: float, capacity: float, collapse_ratio: float = 0.05) -> list[dict]:
    who = f"Tu es {p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits} Réponds uniquement par un objet JSON."
    body = (f"La veillée touche à sa fin. Le lac est à {100 * est / capacity:.0f} % ({lake_level(est, capacity, collapse_ratio)}).\n"
            "Propositions de règle sur la table :\n" + "\n".join(table) +
            "\nPour laquelle votes-tu ? Réponds en JSON : {\"vote\": \"<identifiant d'une proposition, ou aucune>\"}")
    return [{"role": "system", "content": who}, {"role": "user", "content": body}]


# ---------------------------------------------------------------- questions typées pour un modèle de décision (système 1)
# Un modèle comme `tev1` ne génère pas de texte : il choisit une option, ou un niveau dans une échelle, et donne les probabilités.
# Ces fonctions décrivent la même décision que `reflex_messages` / `ballot_messages`, sous cette forme.

NARRATION_WIDTH = 800        # caractères du récit : 4 phrases courtes y tiennent ; au-delà, on coupe à la dernière phrase complète
NARRATION_SCHEMA = {"type": "object", "properties": {"recit": {"type": "string", "maxLength": NARRATION_WIDTH}},
                    "required": ["recit"], "additionalProperties": False}
NARRATION_MAX_TOKENS = 400
NARRATION_TEMPERATURE = 0.3      # un récit fidèle plutôt qu'inventif : à 0,7, un petit modèle enjolive (« le lac à son apogée »)


def narration_messages(facts: list[str]) -> list[dict]:
    """Le récit de la saison par un narrateur externe et omniscient, pour le joueur : il sait tout (les vraies prises, les
    mensonges non découverts) et résume la situation à partir des seuls faits de la liste, sans rien inventer."""
    who = ("Tu es le narrateur d'une histoire de pêcheurs au bord d'un lac. Tu n'es pas un personnage de la vallée : tu vois et "
           "tu sais tout, y compris ce que les villageois ignorent. Réponds uniquement par un objet JSON.")
    ask = ("La saison vient de finir. Voici ce qui s'est vraiment passé :\n"
           + "\n".join(f"- {f}" for f in facts)
           + "\n\nRésume cette saison en 3 à 4 phrases courtes, à la troisième personne, comme un narrateur. Reste fidèle à la "
             "liste et n'invente rien : ne parle que de ce qui y est. N'écris aucun chiffre, sauf ceux de la liste (les chiffres "
             "exacts de la saison sont ajoutés après ton récit). Tu peux dire ce que les personnages ignorent "
             "(« sans que personne ne le sache, … »). S'il n'y est question ni de règle, ni d'accusation, n'en parle pas. "
             "Pour un lac, reprends le mot de la liste, sans l'exagérer. Quand tu cites quelqu'un, reprends son nom et ce que la "
             "liste dit de lui, sans le confondre avec un autre. Des phrases simples et complètes, en bon français. "
             "Réponds en JSON : {\"recit\": \"<le récit>\"}")
    return [{"role": "system", "content": who}, {"role": "user", "content": ask}]


def narration_numbers_message(extra: list[str]) -> str:
    """Le reproche fait au narrateur dont le récit contient des nombres absents des faits : une seconde chance, sans eux."""
    return (f"Ton récit contient des nombres qui ne sont pas dans la liste : {', '.join(extra)}. N'écris aucun chiffre qui n'y est "
            "pas ; sans chiffre, c'est très bien. Recommence le récit, en 3 à 4 phrases courtes. "
            "Réponds en JSON : {\"recit\": \"<le récit>\"}")


def catch_levels(boat_capacity: float, n: int = 10, lo: float = 0.0) -> list[float]:
    """Les niveaux de prise proposés au modèle de décision : de la prise minimale à la capacité de la barque, en `n` paliers."""
    top = float(cap_text(boat_capacity, 1))           # jamais au-dessus de la limite (3,636 t : 3,6 t, pas 3,7)
    return [min(round(lo + i * (boat_capacity - lo) / (n - 1), 1), top) for i in range(n)]


def reflex_system_one(p, obs: dict) -> dict:
    """La prise de routine en question typée : l'état (les mêmes lignes que `reflex_messages`), une échelle de prises."""
    msgs = reflex_messages(p, obs)
    state = msgs[0]["content"].replace(" Réponds uniquement par un objet JSON.", "") + "\n" + \
        msgs[1]["content"].rsplit("\n", 1)[0]
    levels = catch_levels(obs["boat_capacity"], lo=obs.get("min_catch", 0.0))
    criteria = [f"{t:g} t" + (" : il reste à quai" if t == 0 else "") for t in levels]
    if obs.get("outing"):          # une sortie : quand il ressort, pour combien de temps, combien (le lieu reste celui de son plan)
        return {"state": state, "values": {"prise": levels},
                "questions": {"quand": {"type": "choice", "criteria": {k: k for k in QUAND},
                                        "instructions": "Quand ce pêcheur ressort-il en mer (ou plus de la saison) ?"},
                              "duree": {"type": "choice", "criteria": {"courte": "sortie courte, 3 heures de pêche",
                                                                        "longue": "sortie longue, 7 heures de pêche"},
                                        "instructions": "Cette sortie est-elle courte ou longue ?"},
                              "prise": {"type": "score", "criteria": criteria,
                                        "instructions": "Combien de tonnes ce pêcheur vise-t-il pour cette sortie, vu l'état du lac, "
                                                        "son plan et les règles ?"}}}
    return {"state": state, "values": {"prise": levels},
            "questions": {"prise": {"type": "score", "criteria": criteria,
                                    "instructions": "Combien de tonnes ce pêcheur pêche-t-il cette saison, vu l'état du lac, "
                                                    "ses engagements et les règles ?"}}}


# Le vote sur une exclusion (ou une réautorisation) : « oui » ou « non » par proposition, selon sa confiance envers le pêcheur
# visé, sa morale (le caractère) et ses intérêts (sa situation).
SANCTION_MAX_TOKENS = 40


def sanction_schema(ids: list[str]) -> dict:
    return {"type": "object", "properties": {i: {"enum": ["oui", "non"]} for i in ids}, "required": list(ids),
            "additionalProperties": False}


def sanction_messages(p, items: dict[str, str], situation: str) -> list[dict]:
    who = f"Tu es {p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits} Réponds uniquement par un objet JSON."
    body = ("La veillée touche à sa fin. La vallée vote sur ces propositions ; tu votes selon ta confiance, ta morale et tes "
            f"intérêts. {situation}\n" + "\n".join(f"- {i} : {t}" for i, t in items.items())
            + "\nRéponds en JSON : {" + ", ".join(f"\"{i}\": \"oui\" ou \"non\"" for i in items) + "}")
    return [{"role": "system", "content": who}, {"role": "user", "content": body}]


def sanction_system_one(p, items: dict[str, str], situation: str) -> dict:
    """Le même vote en questions typées : une question oui/non par proposition (la probabilité du oui)."""
    state = f"{p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits}\n{situation}"
    return {"state": state, "questions": {i: {"type": "noul", "instructions": f"Ce pêcheur vote-t-il pour : {t}"}
                                          for i, t in list(items.items())[:25]}}


def ballot_system_one(p, proposals: dict[str, str], est: float, capacity: float, collapse_ratio: float = 0.05) -> dict:
    """Le bulletin de vote en question typée : `proposals` = identifiant → description (« 1.5 t par pêcheur, proposée par… »)."""
    state = (f"{p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits}\n"
             f"La veillée touche à sa fin. Le lac est à {100 * est / capacity:.0f} % ({lake_level(est, capacity, collapse_ratio)}).")
    criteria = {**dict(list(proposals.items())[:25]), "aucune": "aucune de ces propositions"}   # 26 options au plus
    return {"state": state,
            "questions": {"vote": {"type": "choice", "criteria": criteria,
                                   "instructions": "Pour quelle proposition de règle ce pêcheur vote-t-il ?"}}}


# L'élection de l'élu d'un village : chaque pêcheur vote pour celui qui, selon lui, parlera le mieux au conseil pour le village.
ELECTION_MAX_TOKENS = 10


def election_schema(ids: list[str]) -> dict:
    return {"type": "object", "properties": {"vote": {"enum": list(ids)}}, "required": ["vote"], "additionalProperties": False}


def election_messages(p, items: dict[str, str], situation: str, hamlet: bool = False) -> list[dict]:
    who = f"Tu es {p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits} Réponds uniquement par un objet JSON."
    role = ("Ton village choisit son élu, à qui l'ancien fait porter les faits d'ordre public (mensonges et infractions établis, comptes "
            "du lac, règles et exclusions des autres veillées) : à ta veillée, c'est lui qui dit ce qu'il en rapporte, ou se tait. Tu "
            "votes pour celui que tu juges le plus apte à te dire la vérité et à défendre le village, selon ta confiance et ta morale. "
            if hamlet else
            "Ton village choisit celui qui siégera pour lui au conseil de la vallée, chez l'ancien : il y parlera et y votera au "
            "nom de tous les pêcheurs du village, toi compris, et ceux-ci subiront ses décisions. Tu votes pour celui que tu "
            "juges le plus apte à défendre tes intérêts et ceux du village, selon ta confiance et ta morale. ")
    body = (role + f"{situation}\n"
            + "\n".join(f"- {i} : {t}" for i, t in items.items())
            + "\nPour qui votes-tu ? Réponds en JSON : {\"vote\": \"<identifiant>\"}")
    return [{"role": "system", "content": who}, {"role": "user", "content": body}]


def election_system_one(p, items: dict[str, str], situation: str, hamlet: bool = False) -> dict:
    """La même élection en question typée : un choix parmi les pêcheurs du village."""
    state = f"{p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits}\n{situation}"
    return {"state": state, "questions": {"vote": {"type": "choice", "criteria": dict(list(items.items())[:26]),
                                                   "instructions": ("Qui ce pêcheur choisit-il pour élu de son village, à qui l'ancien "
                                                                    "fait porter les faits d'ordre public ?" if hamlet else
                                                                    "Qui ce pêcheur choisit-il pour siéger au conseil de la "
                                                                    "vallée au nom de son village ?")}}}


# Le bilan d'un villageois qui n'était pas au conseil : ce que l'ancien lui en rapporte, et ce qu'il en pense de chacun.
DEBRIEF_MAX_TOKENS = 70
def debrief_schema(ids: list[str] | None = None) -> dict:
    return {"type": "object", "properties": {"confiance": trust_schema(ids)}, "required": ["confiance"],
            "additionalProperties": False}


DEBRIEF_SCHEMA = debrief_schema()


def debrief_messages(p, lines: list[str], trust: str, situation: str) -> list[dict]:
    who = (f"Tu es {p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.experience} ans de pêche sur le lac. {p.traits} "
           "Réponds uniquement par un objet JSON.")
    body = ("Tu n'étais pas au conseil de la vallée, chez l'ancien : ton élu y parlait pour ton village. Voici ce que l'ancien "
            f"t'en rapporte, et ce que tu sais des autres pêcheurs :\n{_bullets(lines, 'rien de particulier')}\n{trust}\n"
            f"{situation}\nCe que tu apprends change-t-il ta confiance envers l'un d'eux, selon ta morale et tes intérêts ? "
            "Réponds en JSON : {\"confiance\": {\"<prénom>\": <de -3 à +3>}} (-3 : tu ne le crois plus du tout, +3 : il a "
            "gagné ta confiance ; {} si rien ne change).")
    return [{"role": "system", "content": who}, {"role": "user", "content": body}]


def debrief_system_one(p, lines: list[str], trust: str, situation: str, ids: list[str]) -> dict:
    """Le même jugement en questions typées : une échelle de −3 à +3 par pêcheur (limitée à 26 questions)."""
    steps = [-3, -2, -1, 0, 1, 2, 3]
    state = (f"{p.name}, {p.archetype_label}, du village de {p.hamlet}. {p.traits}\nL'ancien lui rapporte le conseil auquel il "
             f"n'était pas :\n{_bullets(lines, 'rien de particulier')}\n{trust}\n{situation}")
    crit = [f"{s:+d}" + (" : il ne le croit plus du tout" if s == -3 else " : il a gagné sa confiance" if s == 3
                         else " : rien ne change" if s == 0 else "") for s in steps]
    return {"state": state, "values": {i: steps for i in ids[:26]},
            "questions": {i: {"type": "score", "criteria": crit, "instructions": f"Sa confiance envers {i} change de combien ?"}
                          for i in ids[:26]}}


# La route de la patrouille du lac, décidée par son capitaine au début de la saison.
PATROL_MAX_TOKENS = 170


def patrol_schema(targets: list[str], legs: int, days: int) -> dict:
    step = {"type": "object", "properties": {"cible": {"enum": list(targets)}, "jours": {"type": "integer", "minimum": 1,
                                                                                        "maximum": days}},
            "required": ["cible", "jours"], "additionalProperties": False}
    return {"type": "object", "properties": {"raison": {"type": "string", "maxLength": 160},
                                             "etapes": {"type": "array", "items": step, "minItems": 1, "maxItems": legs}},
            "required": ["raison", "etapes"], "additionalProperties": False}


def patrol_messages(p, capacity: float, villages, lines: list[str], legs: int, days: int, world: str | None = None) -> list[dict]:
    body = (f"Une saison de pêche va s'ouvrir. Tu as {days} jours de mer à répartir sur {legs} étape{'s' if legs > 1 else ''} au plus. "
            f"Voici ce que tu sais, zone par zone :\n{_bullets(lines)}\n\n"
            "Une étape est une zone du lac (un village, ou « large ») où tu passes les jours que tu y mets, en mesurant les barques de "
            "ceux qui y pêchent ; ou un pêcheur que tu suis de près (son identifiant), que tu mesures où qu'il aille. Où vas-tu, "
            "combien de jours à chaque étape, et pourquoi ? Réponds en JSON : {\"raison\": \"<une phrase>\", \"etapes\": "
            "[{\"cible\": \"<zone ou identifiant>\", \"jours\": <nombre>}]}")
    return [{"role": "system", "content": persona(p, capacity, True, villages, world)}, {"role": "user", "content": body}]
