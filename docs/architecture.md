# FILETS — architecture, temps, communication, stockage

Ce document explique comment les morceaux du jeu se parlent et où vont les données. Le détail des réglages est dans le
[README](../README.md). Les diagrammes UML (classes par partie, cas d'utilisation, séquences, communication) sont dans
[docs/uml](uml/) (voir la section « Documentation et diagrammes UML » du [README](../README.md#documentation-et-diagrammes-uml)).

## 1. Architecture

```
 Godot (menu, scène, pilotage)        navigateur, script, tableau de bord
        │  ▲                                   │ REST JSON (/api/…, doc sur /docs)
        │  │ WebSocket JSON (/ws)              │
        ▼  │                                   ▼
   service « bridge » : API FastAPI (REST + WebSocket) ◄──┐
        ▲                                                   │
        │ Kafka (topics : events, indicators, commands, status, deadletter)
        │                                                   │
        ├──────────► MOTEUR PYTHON (asyncio) ───────────────┤───► Ollama : /v1/chat/completions (Qwen, réflexion)
        │            monde, agents, horloge                 │            /v1/systemone (tev1, décisions simples)
        │                 │        │                        │            /api/embed (plongements du RAG)
        │                 │        └── RAG ───► PostgreSQL + pgvector (corpus et souvenirs, avec leur vecteur)
        │                 └── archive ───────► stockage objet S3 (documents du corpus, fichiers des parties)
   service « indicators »             service « store »
   (calcule en flux)                  (historique : PostgreSQL, ou SQLite)
```

| Processus | Rôle |
|---|---|
| **Moteur** (`python -m filets serve`) | Le « salon » : attend `start_game`, joue la partie (lac, pêcheurs, veillées, normes), appelle les IA, publie tout ce qui arrive. Un seul processus asyncio. |
| **indicators** | Lit `filets.events`, recalcule les indicateurs (stock en % de la capacité, norme, promesses, tokens par système…) et les publie. Il se place seul sur le dernier `run_start` : démarré avant, pendant ou après la partie, il aboutit aux mêmes chiffres. |
| **store** | Range événements et indicateurs dans **PostgreSQL** (`storage.history: postgres`) ou SQLite (`data/history.db`), pour les requêtes d'analyse. Il ne valide sa position dans Kafka qu'après l'écriture en base. |
| **bridge** | L'**API FastAPI** sur `:8765` : WebSocket pour Godot (`/` et `/ws`, protocole inchangé) et REST pour tout le reste (`/api/status`, `/api/catalog`, `POST /api/commands`, `/api/runs`, `/api/runs/{id}/events`, `/api/runs/{id}/memories`). Documentation essayable sur `/docs`. Elle n'écoute que sur 127.0.0.1 (aucune authentification). |
| **PostgreSQL + pgvector** | Avec `config/data.yaml` : le RAG (passages du corpus et souvenirs des agents, avec leur vecteur) et l'historique des parties. |
| **Stockage objet S3** | Avec `config/data.yaml` : les fichiers bruts, à savoir les documents du corpus et l'archive de chaque partie (`events.jsonl`, `indicators.jsonl`, `config.json`, `summary.json`). MinIO dans `docker-compose.yml`, ou tout service S3 (AWS…). |
| **Godot** | Affiche, ne décide rien : menu, carte de la vallée, fil des interactions, inspecteur d'agent, barre de pilotage. |
| **Ollama** | Serveur de modèles locaux. Seul le moteur lui parle. |

Sans Kafka (`serve` seul, ou les tests), un bus en mémoire (`LocalBus`) a la même interface et le moteur ouvre lui-même l'API : c'est le mode des essais rapides. Sans `config/data.yaml`, le RAG reste en mémoire (BM25) et l'historique dans SQLite : aucun service à lancer.

**Batch.** `python -m filets batch --bus kafka` lance lui-même les services `indicators` et `store` qui manquent, attend que `store` ait archivé toute la série, puis n'arrête que ceux qu'il a lancés. Pendant un batch, Godot grise son pilotage et explique pourquoi.

### Godot et Ollama : il n'y a pas de lien direct

Godot n'appelle jamais un modèle. Le chemin d'une décision de pêcheur (son plan de saison, puis chaque sortie ; détail : [peche.md](peche.md)) :

1. le moteur construit le contexte de l'agent (son état du lac, sa mémoire, ce qu'il sait des autres…) ;
2. il envoie à Ollama soit une requête `POST /v1/chat/completions` (Qwen) avec un schéma JSON qui impose la forme de la réponse, soit, pour une décision simple, une **question typée** `POST /v1/systemone` au modèle de décision (§ 4) ;
3. la réponse (un JSON) est validée, devient un événement `decision` ; chaque sortie rentre en un événement `outing`, la déclaration en un `report`, et le bilan de saison en un `catch` ;
4. ces événements partent sur Kafka, l'API les relaie à Godot, qui les dessine (une barque sort, « +3,2 t », une ligne dans le fil).

Dans l'autre sens, ce que fait le joueur dans Godot (démarrer, pause, vitesse, rumeur, sécheresse…) est une **commande** JSON : Godot → API (WebSocket) → `filets.commands` → moteur, qui la lit toutes les 50 ms, la valide et la tient pour un événement `injection`. Un script peut envoyer la même commande en REST (`POST /api/commands`) : elle est validée avant de partir (422 si elle ne l'est pas).

## 2. Temporalité et horloge

Le monde a son propre temps, **simulé**, en jours : une saison dure 30 jours. Chaque événement porte deux temps :

* `sim_time` : quand il se passe dans le monde ;
* `processed_at` : quand le système l'a traité (temps réel, pauses déduites).

Le calendrier d'une saison : J0 06:00 ouverture de la pêche ; J20 fermeture ; J25 18:00 veillée ; J29 fin de veillée et vote ; J29,9 repeuplement et bilan.

Le temps simulé est un nombre de jours (`sim_time`) : c'est lui qui ordonne les événements et borne ce que chacun savait (`info_horizon`). Il se
lit aussi en toutes lettres : `World.when(t)` donne « saison 2 (été), jour 25, le soir (18 h) » (`clock.fmt_text`), `World.phase_text(t)` ce que
fait la saison à cet instant, `World.calendar_text()` le calendrier. Chaque événement porte ce texte (`sim_text`) ; chaque invite
(`prompts.time_lines`), chaque souvenir et chaque ligne du suivi du lac aussi, si bien qu'un agent sait quand il agit, ce qu'il reste de pêche et
quand aura lieu la veillée, sans déchiffrer une étiquette codée (`sim_label`, « S2 · J25 18:00 », ne sert plus qu'à l'interface).

Il n'y a qu'un seul mode de temps (spécification : [temps.md](temps.md)), mené par un **ordonnanceur à événements** (`scheduler.py`, un par saison) :

* **Réfléchir ne prend pas de temps, agir en prend.** Une décision d'agent (IA ou règle) est instantanée dans le monde : elle a un *horizon* (l'instant dont elle ne voit pas la suite), et l'horloge ne le dépasse pas tant qu'elle n'est pas rendue. Une sortie en mer (un jour), la route vers un autre lac, une prise de parole durent. La lenteur d'une IA ne fait donc perdre aucune sortie et ne change rien au monde.
* **La file** est classée sur (temps simulé, classe d'acteur, clé tirée de la graine). Les décisions dont l'horizon tombe dans un intervalle où aucun effet ne s'applique sont demandées **ensemble** et tournent en parallèle (limite : `ModelGate`) ; si une décision peut changer ce que voit la suivante (une sortie finie entre leurs horizons), la suivante attend : c'est une chaîne. Les résultats sont appliqués, et leurs événements émis, dans l'ordre de la file (`EventFactory.defer` / `flush`), jamais dans celui où les modèles répondent : à graine égale, même journal.
* **La pêche** (détail : [peche.md](peche.md)) : chaque pêcheur a un jour de départ tiré dans `time.departure_spread_days` ; son **plan de saison** (grand modèle) a ce jour pour horizon. Ensuite il décide chaque sortie lui-même, à l'ouverture et à chaque retour (quand, où, combien, courte de 3 h ou longue de 7 h ; réflexe tev1 en routine, grand modèle quand `routing.outing_reasons` trouve du nouveau). Les sorties durent des heures, jamais de 21 h à 5 h, plusieurs par jour sont possibles ; chacune retire son poisson du lac **à son retour** (événement `outing`), dans la limite de sa cale ; rien ne part après `fishing_close_day`. À chaque retour il déclare la sortie (`report`) en décidant la suivante ; le dernier retour déclenche bilan et vente, et les indices, par sortie, sont réunis au soir de la veillée.
* **La veillée** : au fil de l'eau (`Village` dans `scheduler.py`) : répliques préparées en parallèle, une seule personne parle à la fois (`time.speech_minutes`), préparation refaite seulement pour qui a été interpellé ; les veillées de villages différents avancent de front, puis bulletins en parallèle.
* **L'affichage** : entre deux échéances, l'horloge avance à `sim_hours_per_second × vitesse`, accélérée de `idle_speedup` ; pendant une décision, `SimClock.now()` vaut son horizon (`SimClock.local`). Pause, vitesse et arrêt viennent de `control.py`. L'état du moteur dit qui réfléchit (`thinking`).
* Le temps n'a plus qu'un mode (ordonnanceur à événements, voir [temps.md](temps.md)) : `time.mode`, la commande `set_mode` et `run_start.mode` ont disparu.

Ce qui réduit l'attente sans fausser le monde :

* entre deux échéances, l'horloge accélère (`idle_speedup`, × 40) : on ne regarde pas un monde vide ;
* la **vitesse** (× 1/16 à × 16, ou « max ») se change à tout moment ; **la pause** fige tout, y compris les appels aux IA ;
* les IA lentes ne ratent plus de fenêtre : le monde les attend (l'incident `missed_window` a disparu) ;
* le **système 1** (§ 4) réduit le temps de réflexion lui-même, et le modèle de décision open plus encore.

## 3. Communication et mémoire

### Ce qui circule : des événements JSON

Tout fait du monde est un événement avec la même enveloppe (`event_id`, `run_id`, `seq`, `sim_time`, `processed_at`, `actor`, `payload`) et un `payload` décrit par un schéma JSON (`schemas/*.json`, exportés par `python -m filets schemas`). Les natures : `decision`, `utterance`, `proposal`, `support`, `promise`, `accusation`, `norm_adopted`, `catch`, `sale`, `lake_update`, `lake_cells` (le poisson de chaque parcelle des lacs), `llm_call`, `incident`, `injection`, `memory_write`, `narration` (le récit de la saison par l'ancien), `report` (la prise déclarée à l'ancien, et la vraie), `clue` (un indice : patrouille, barque vue, train de vie), `lake_audit` (les comptes du lac), `lie_discovered` (un mensonge établi sur indices), `trust` (la confiance des autres envers un pêcheur), `sanction_proposal`, `sanction_vote`, `sanction_result` (proposer et voter d'interdire un pêcheur de pêche, ou de le réautoriser), `ban` (interdit de pêche, ou levée), `election` (l'élu d'un village pour la saison), `patrol_route` (la route de la patrouille du lac, décidée par l'ancien), `patrol` (installée ou retirée par le conseil), `world_event` (un événement du climat), et, dans `season_start.conditions`, la saison de l'année et ses facteurs…

### La veillée

Chaque tour de parole est un événement `utterance` (qui parle, à qui, ce qu'il a entendu avant). Ses effets sont des événements séparés :

* une **proposition** de quota ; deux quotas à moins de 0,75 t l'un de l'autre sont la même proposition (celui qui propose la deuxième la soutient) ;
* un **soutien**, une **promesse**, une **accusation** ;
* le **vote de clôture** : chaque pêcheur à IA qui n'a soutenu aucune proposition remplit un **bulletin** (une question à choix au modèle de décision, ou à défaut au petit modèle ; réponse : l'identifiant d'une proposition ou « aucune ») ; à défaut de réponse, il vote pour la proposition la plus proche de ce qu'il a dit vouloir (à 1,5 t près), ou s'abstient s'il n'a rien dit de chiffré ;
* une proposition soutenue par **au moins la moitié des pêcheurs présents** devient une **règle** (`norm_adopted`) pour la saison suivante.

À l'ouverture de la veillée, les indices de la saison sont réunis (par sortie pour la patrouille et les voisins ; l'ancien établit un mensonge sur le cumul des indices) (`clue`, `lake_audit` : patrouille, voisins, départs vus, train de vie, comptes du lac ; les tricheurs gardent les leurs pour eux, et l'on ne dénonce pas un ami), et l'ancien relate ce qu'ils établissent (`lie_discovered`). Il relate, il ne sanctionne pas : la confiance, chaque agent la juge dans sa réplique, selon sa morale et ses intérêts (`trust`, avec `by` et `delta` ; une IA par son champ `confiance`, un agent à règles selon son caractère), et chaque parole est présentée avec la confiance qu'on fait à celui qui la dit. Un pêcheur peut proposer d'interdire un autre de pêche, ou de réautoriser un exclu (`sanction_proposal`) ; les pêcheurs présents votent (`sanction_vote` : bulletin pour les IA, caractère pour les agents à règles), et la décision prise à la moitié des voix (`sanction_result`, `ban`) vaut dès la saison suivante. La patrouille du lac suit le même chemin que l'exclusion : un élu la propose (`sanction_proposal`, action `patrouille` ou `fin_patrouille`, sans cible), le conseil vote, elle sort dès la saison suivante (`patrol`) et coûte à chaque pêcheur. Au premier tour, tout le monde parle ; dès le deuxième (`scenario.quiet_listeners`), seuls ceux qui ont une raison apparue depuis leur dernière parole (on s'adresse à eux, on les nomme ou les accuse, une proposition concurrence la leur) reprennent la parole, les autres votent au bulletin.

**Le conseil des élus et ce qui se décide entre deux saisons.** Au conseil de la vallée ne siègent que l'ancien et **un élu par village** (`scenario.council`). Entre deux saisons, `World.prepare_season` (le même pas pour les deux orchestrations) fait, dans cet ordre : le **bilan** des villageois absents du dernier conseil (`debrief` : chacun juge ce que l'ancien lui en rapporte, par un petit appel pour une IA, par `policies.trust_rule` pour un agent à règles), puis l'**élection** de chaque village (`elect` : un bulletin par pêcheur, `agents.ballot_election` ; le moteur ne fait que compter les voix) et la **route de la patrouille** (`plan_patrol` : le capitaine, un agent `PAT` à part, décide où aller et combien de jours d'après son dossier, `agents.patrol_decision`, avec un repli sur `patrol_rule` ; `scenario.patrol.enabled: false` supprime tout cela). Chaque décision vient de la réflexion de l'agent ou, pour un agent à règles, de sa règle ; le moteur ne pose aucun seuil à leur place.

**Lacs, patrouilles, limite de pêche.** `lakes.resolve_lakes` décrit les lacs (`lake.count` ou `lake.lakes` ; `lakes.random_valley` tire toute la vallée de la graine quand `population.random` est vrai, `config.apply_random_valley`) ; `World.lakes` (un `Lake` par lac), `lake_of(agent)`, `lake_of_hamlet`, `lake_stock()`, `large_zone`/`zone_lake`/`zone_label` (le large de chaque lac est une zone). Un pêcheur observe, pêche et subit le repeuplement de **son** lac ; `lake_update`, `season_start`, `season_end` portent le total (`stock`) et, avec plusieurs lacs, `lakes` (nom → stock) ; les indicateurs gardent les totaux (stock, `stock_ratio`, prises, conformité…) et, avec plusieurs lacs, ajoutent `lakes` (par lac : stock, `stock_ratio`, `collapsed`, `catch` de la saison d'après `catch.lake`) et `lakes_collapsed` ; la vallée n'est `collapsed` que si tous ses lacs le sont, et l'obsolescence se rapporte à la capacité du lac où l'on a pêché. Ce qu'un bateau peut rapporter est `World.hold_of(agent, stock)` : sa cale et au plus `economy.hold_fraction` du stock de son lac, partagé entre les bateaux du lac en proportion de leur cale, calculé sur le stock de l'ouverture de la saison (`season_stock`, le même pour tous quel que soit l'ordre des retours) ; l'invite utilise l'estimation du pêcheur, plafonnée à la capacité du lac. Le rationnement se compte lac par lac, sur ce que chacun peut vraiment prendre. Le lac où l'on pêche est celui du village (`lake_of`) ou celui que le pêcheur choisit (`Agent.lake_choice`, `catch.lake`) : `World.lake_options` donne les autres lacs à un pêcheur (`obs["lake_options"]`, ce qu'il en croit de loin, la route, sa part), `distance`/`travel_factor`/`travel_cost` la contrainte (`outings(…, lake)`, `apply_catch(…, lake_name)`), `policies.lake_choice_rule` le choix d'un agent à règles, `agents.decide_catch` celui d'une IA (champ `lac`, `answer_schema(…, lakes)`), `routing` envoie au système 2 un pêcheur dont un autre lac paraît mieux fourni. `World.patrol_agents` : une patrouille par capitaine (`scenario.patrol.count`), `patrol_cover` dit laquelle a croisé une barque, `plan_patrol` les envoie à tour de rôle (`patrol_rule(…, taken)` évite ce que les premières couvrent). Côté menu, `generate_world(…, lakes, patrols, mode)` (`random` : la graine seule) et `validate_lakes`.

**Mailles.** `lakes.lake_parcels(n, seed)` découpe chaque lac en parcelles de la maille `lakes.GRID` (30 × 30) : une tache d'un seul tenant au bord ondulé, chaque parcelle avec sa profondeur, sa part du poisson (`share`) et sa chance (`luck`). `Lake` garde le poisson de chaque parcelle (`cells`, `cap_cells`) ; `stock` en est la somme (le fixer redistribue en proportion), `take(amount, at)` vide d'abord la parcelle `at` et ses voisines (noyau gaussien, selon le poisson de l'ouverture, `open_season`), `regrow` garde la logistique du lac entier et la répartit, puis `MIX` du poisson regagne ses coins ; `fill_near(at)` dit ce qu'un coin a gardé. `lakes.village_positions` pose les villages (la carte les reprend) ; `World.sectors` donne à chaque village sa rive (les parcelles plus proches de lui), `World.spot_of` le coin d'un pêcheur (règle de son expérience, `Agent.spot`, `Agent.spots`), `apply_catch` y applique la chance de la parcelle quand `economy.luck` est actif. La carte (world_view.gd) reconstruit l'eau à partir des parcelles (`_build_field`, la même image que le shader), pose les maisons sur leurs lots (`LOTS`, obstacles) et fait marcher les personnages sur les pas (`STEPS`, `AStarGrid2D` : `walk` à terre, `sail` sur l'eau) ; la caméra (`zoom_at`, `pan`, `_scr`) déplace le calque du monde, les bulles et cadrans restent à l'écran.

**Règles.** `filets/rules.py` définit les types de règles (quota, réserve, repos, limite de sorties, taille de bateau maximale), leurs textes et les tolérances de fusion et de vote. `Norm` et `Proposal` portent `kind`, `value`, `target` et `until_season`. `policies.propose_rule` choisit le type selon l'archétype et la situation ; `policies` décide aussi du respect (IA ou caractère de l'agent à règles). `World.spot_of` évite une réserve respectée, `apply_catch` calcule `breach` (violation). Les indicateurs `rules_in_force`, `rule_kinds` et `rule_breachers` les comptent.

**Vallée, bateaux, saison de l'année.** `profiles.build_population` génère les villages (`VILLAGE_NAMES`), les pêcheurs et leurs bateaux (`economy.boats` : cale et entretien) d'après `population.villages`, `fishers`, `boat_mix` et la graine (chaque pêcheur a sa propre suite de tirages : ajouter un pêcheur ou un village ne rebat pas les autres fiches ; la graine décide aussi de la mise en place) ; `World.hold` est la part de chaque bateau dans la moitié du lac. Le menu demande une vallée au moteur par la commande `generate_world` (`Engine.generate`), qui remplace la composition de base du catalogue. `climate.py` donne la saison de l'année et les événements (hasard à part), et `World.outings` les sorties de chaque pêcheur (`economy.outings` par saison) : le temps de chaque jour (`Climate.calendar`, le même pour tout le lac, plus rude pour les petits bateaux), la chance du pêcheur (sa forme de la saison, qui se prolonge, et sa forme du jour) et ce que chaque sortie rapporte ; tiré par pêcheur et par saison, donc indépendant de l'ordre des sorties. `World.apply_catch` les additionne (chaque sortie plafonnée à sa part de la cale) et publie `catch.outings`.

**Mode village (`scenario.communication: hamlet`).** Une veillée par village, chacune avec son élu. Avant elles, les rencontres entre villages (`encounter`), puis le relais de l'ancien à chaque élu (`delegate_relay`). Chaque élu choisit ce qu'il rapporte à sa veillée (`delegate_report`). Une veillée ne décide que pour ses pêcheurs (`ban`, partout) et pour sa rive (`shore_ban`, pour les autres). Détail : [temps.md](temps.md) (« Mode village ») et [uml/sequences.md](uml/sequences.md#i-la-veillée-de-village-mode-hamlet).

### Mémoire personnelle et collective

* **Personnelle** : chaque agent a son flux de souvenirs datés. À chaque décision, il retrouve les plus utiles par **récence, importance et pertinence**. La pertinence est mesurée par BM25 sur les mots (par défaut), ou par la **similarité de sens** des vecteurs dans pgvector (`rag.backend: pgvector`, § 6). Ses **engagements** (une promesse faite, une accusation reçue) sont épinglés : ils reviennent à chaque décision tant qu'ils sont d'actualité, même s'il compte les trahir. Il garde aussi la suite de ses propres constats du lac (`stock_seen`) pour en voir la tendance.
* **Le carnet** : ce que l'agent est seul à savoir (ses vraies prises et ce qu'il en a déclaré, si son mensonge a éclaté), ses engagements et sa confiance envers les autres, en quelques lignes, dans chaque décision.
* **Collective** : ce que tout le monde peut savoir. Les règles adoptées, les prises **déclarées** à l'ancien (et la vérité des mensonges découverts), ce qui s'est dit à la veillée, les rumeurs du joueur (présentes dans chaque décision, deux saisons), et un **corpus** de récits et de comptes (`corpus/`, retrouvé par pertinence). Avec pgvector, les souvenirs de tous les agents d'une partie forment une mémoire collective interrogeable par le sens : `GET /api/runs/{id}/memories?q=…&agent=F01&until=12.5`.
* Rien n'est retrouvé avant son instant : un agent n'agit jamais sur une information qu'il n'avait pas encore (C6, vérifié). Avec pgvector, ce filtre (et celui du hameau pour le corpus) est dans la requête SQL elle-même.

### Pas de perte d'information

* **Journal d'abord.** Chaque événement est écrit dans `runs/<id>/events.jsonl` par le moteur lui-même, juste après l'avoir confié au bus (avec Kafka, l'envoi réseau part ensuite, en tâche de fond) et sans dépendre de Kafka : même si un service tombe, la partie est complète et rejouable (`python -m filets replay <id>`, sans aucun appel d'IA). Avec un stockage objet, ces fichiers sont archivés à la fin de la partie.
* **Kafka comme intergiciel.** Producteur `acks=all` et idempotent, une seule partition pour `filets.events` (ordre total garanti), conservation 7 jours (une heure pour l'état du moteur). Les services lisent à leur rythme et reprennent au dernier `run_start`.
* **Historique sans perte ni doublon.** Le service `store` écrit dans la base, valide la transaction, et seulement ensuite valide sa position dans Kafka. Une panne entre les deux fait relire quelques messages, que l'écriture idempotente (`ON CONFLICT DO NOTHING`) ignore.
* **Souvenirs écrits avant d'être cherchés.** Avec pgvector, un souvenir attend dans une file et toute recherche commence par écrire la file (un seul lot de vecteurs, une seule requête). Si la base tombe en cours de partie, la recherche se rabat sur BM25 en mémoire : aucune décision n'est privée de contexte.
* **Validation partout.** Un événement non conforme à son schéma n'est jamais perdu en silence : il va dans `filets.deadletter` et un `incident` le dit. Il en est de même d'une commande invalide.
* **Vérification.** `python -m filets verify <id>` contrôle les schémas, l'ordre, la monotonie du temps simulé et l'absence d'information venue du futur.
* **Communication avec les IA : JSON.** Requêtes et réponses sont du JSON (API compatible OpenAI, et `/v1/systemone` d'Ollama), avec une limite de débit, des reprises et le décompte des tokens de chaque appel (`llm_call`).

## 4. Économie de tokens : système 1 et système 2

Chaque appel à un modèle coûte du temps, de l'énergie, et des tokens facturés sur une API. Le profil `llm.reflection: adaptive` répartit l'effort, comme Kahneman oppose le réflexe et la réflexion :

| | Système 1 — réflexe | Système 2 — réflexion |
|---|---|---|
| Quand | prise de **routine** : lac à plus de 70 % et qui ne baisse pas, un engagement ou une règle à suivre, aucune rumeur, finances correctes ; **bulletins de vote** | tout le reste : première saison, lac qui baisse ou sous 70 %, rumeur, finances tendues, rien pour guider ; **toutes les paroles de la veillée** |
| Contexte | une dizaine de lignes (≈ 150 tokens) | contexte allégé (≈ 1 500 tokens pour une prise ; pour une réplique, un contexte de veillée environ un tiers plus court, sans archives) |
| Réponse | un niveau ou une option : `{"prise": 3.3}`, `{"vote": "P1"}` | la justification (ce que l'agent constate du lac), puis le nombre |
| Modèle | le **modèle de décision open** (tev1 0,8B) s'il y en a un, sinon le petit modèle de langage | celui de l'agent (Qwen 3B ou 1,5B) |

**Le modèle de décision open (`config/ollama_open.yaml`, menu « Ollama · rapide + réflexes open »).** Un modèle de langage génère du texte, token après token, même pour répondre « 3 ». Un modèle de décision « système 1 » (`tev1` de Together AI, affiné à partir de Qwen 3.5, 0,8 Md de paramètres, environ 0,8 Go) répond à une **question typée** sur un état donné, via `POST /v1/systemone` d'Ollama, qui suit l'API « Jev » de TypeSafe. Le modèle demande Ollama 0.40.4 ou plus :

* `score` : une échelle ordonnée (2 à 26 niveaux). La prise de routine est une échelle de 10 niveaux, de la prise minimale d'une sortie (1 t) à la capacité de la barque. La réponse est le niveau moyen pondéré par les probabilités (3,5 tombe entre le niveau 3 et le niveau 4), et le moteur le convertit en tonnes ;
* `choice` : une option parmi 2 à 26. Le bulletin de vote propose les propositions de la veillée, plus « aucune » ;
* `noul` : la probabilité que ce soit vrai.

La réponse tient en un ou deux tokens, avec les probabilités de chaque option et une **confiance**, c'est-à-dire la concentration de ces probabilités (pas la chance d'avoir raison). La confiance est notée dans la justification (« Réflexe (système 1, tev1:0.8b) : lac sain et stable. Confiance 0.82. »). Si le modèle manque (Ollama trop ancien, modèle non téléchargé), la partie se lance quand même et ces décisions passent par le petit modèle de langage : une économie en moins, aucune décision perdue. Ollama le présente comme expérimental, à ne pas utiliser pour des décisions à fort enjeu sans relecture : ici, il ne décide que de prises de routine et de bulletins, et chaque réponse est tracée.

Chaque `llm_call` et chaque `decision` porte son système (`S1` / `S2`) et son niveau (`reflexe`, `petit`, `grand`), et les indicateurs comptent appels et tokens par système (`llm_calls_s1`, `llm_tokens_s2`…). On peut donc dire ce que la réflexion a coûté et ce que le réflexe a épargné. Les profils `rapide` et `complete` passent tout en système 2 (`complete` reste le profil de référence des expériences).

**Fiabilité des données.** La forme de la réponse est imposée au fournisseur par un schéma JSON (Ollama : décodage contraint, aucun champ oublié, textes bornés), ou par le type de la question pour le modèle de décision. Une graine stable par partie, agent, saison, nature et tour est envoyée (même configuration, mêmes réponses). Toute décision qui retombe sur la règle de repli est marquée `fallback` et signalée par un incident, donc comptée.

## 5. Bibliothèques asynchrones

Tout ce qui attend (un modèle, Kafka, la base, le stockage objet) est attendu sans bloquer, dans une seule boucle asyncio par processus :

| Pour | Bibliothèque | Où |
|---|---|---|
| les modèles (Ollama, Groq…) et les plongements | **httpx** (`AsyncClient`) | moteur (`llm.py`, `vectors.py`) |
| l'API REST + WebSocket | **FastAPI** sur **uvicorn**, dans la boucle du moteur ou du service | `api.py` |
| Kafka côté services | **aiokafka** (consommateurs `async for`, producteur idempotent) | `aio.py`, `services/` |
| PostgreSQL + pgvector | **asyncpg** (pool de connexions, type `vector` déclaré par `pgvector.asyncpg`) | `vectors.py`, `pgstore.py` |
| le stockage objet S3 | **miniopy-async** | `objects.py` |

Le moteur garde `confluent-kafka` pour publier : publier y est déjà un simple dépôt dans la file de librdkafka, sans attente.

## 6. Stockage : PostgreSQL + pgvector et stockage objet

```
docker compose --profile data up -d     # PostgreSQL 17 + pgvector (127.0.0.1:19432), MinIO S3 (127.0.0.1:19000)
ollama pull embeddinggemma              # plongements multilingues, 768 dimensions
python -m filets serve --config config/data.yaml --llm ollama_open     # ou simplement : .\start.cmd
```

| Donnée | Où | Pourquoi |
|---|---|---|
| passages du corpus et leur vecteur | PostgreSQL, table `rag_chunks_768` | recherche par le sens, droits (hameau, instant simulé) appliqués dans la requête ; vectorisés une fois (l'empreinte du corpus rendu sert de clé) |
| souvenirs des agents et leur vecteur | PostgreSQL, table `rag_memories_768` | mémoire personnelle (score récence + importance + pertinence calculé par la base) et mémoire collective interrogeable |
| événements, indicateurs, runs | PostgreSQL, tables `events` (JSONB, index GIN), `indicators`, `runs`, et les vues `v_catches`, `v_season_indicators`… | analyse en SQL (`python -m filets query analysis/queries_pg.sql --pg`), écrit par le service `store` ou `python -m filets ingest --pg` |
| faits marquants de la partie (lore) et leur vecteur | PostgreSQL, table `rag_lore_768` | le RAG propre à la partie, effacé de la base à sa fin (`drop_lore`) |
| documents sources du corpus | stockage objet, `corpus/<empreinte>/*.md` | le texte brut à côté de ses morceaux vectorisés (chaque passage garde la clé de son document) |
| archive de chaque partie | stockage objet, `runs/<run_id>/…` | conservation hors de la machine de jeu |

**Plongements.** `embeddinggemma` (300 M paramètres, multilingue) tourne sur le **processeur** (`cpu: true`) pour laisser la carte graphique de 6 Go aux modèles de langage. Un cache par texte évite de recalculer la même phrase entendue par huit pêcheurs. Mesure sur cette machine : une partie de 3 saisons à 8 pêcheurs a écrit 624 souvenirs et 29 passages avec leur vecteur. Les tests utilisent un plongement haché sans modèle (`kind: hash`), déterministe.

**Une table par dimension** (`rag_chunks_768`, `rag_chunks_384`…), et chaque ligne porte le nom du modèle qui l'a calculée : deux modèles ne mélangent jamais leurs vecteurs.

**Pourquoi SQLite reste le défaut.** Pour jouer ou tester, aucun service n'est nécessaire. PostgreSQL apporte l'écriture concurrente (moteur et services), le JSONB indexé, la recherche vectorielle dans la base et le partage entre machines. Les vues portent les mêmes noms dans les deux bases.
