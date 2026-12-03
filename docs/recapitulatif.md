# FILETS : construction du projet et flux

Ce document décrit comment FILETS est construit (composants, code, configuration, démarrage, cycle de vie d'une partie) et
par où passent toutes les données (commandes, état, événements, indicateurs, décisions des agents, mémoire, temps, saison,
veillée, interventions, stockage, rejeu). Il s'adresse à un enseignant, à un jury ou à un développeur qui rejoint le projet.

* **Source de vérité** : le code (`filets/`, `godot/`, `config/`, `docker-compose.yml`, `start.ps1`). Les autres documents
  de `docs/` sont cités pour le détail ; quand l'un d'eux contredit le code, c'est le code qui fait foi.
* **État décrit** : le dépôt tel qu'il était le 2026-12-02. Aucune mesure de performance n'est reprise ici.
* **Un seul mode de temps** : un ordonnanceur à événements (voir [temps.md](temps.md)). Les modes synchrone et
  asynchrone ont disparu ; `time.mode` et la commande `set_mode` n'existent plus.

| Partie | Contenu |
|---|---|
| [A. La construction](#a-la-construction) | composants, code, configuration, démarrage, cycle de vie d'une partie |
| [B. Les flux](#b-les-flux) | treize flux principaux (B1 à B13), puis les flux annexes (B14 à B16) |

---

## A. La construction

## A1. Vue d'ensemble

FILETS simule des pêcheurs, des villages et des lacs. Les pêcheurs sont gouvernés par des IA (modèles de langage) ou par des
règles. Le moteur ne fait que compter et appliquer la physique du monde ; chaque action d'un agent vient de sa réflexion
ou de la règle de son archétype.

| Composant | Où il tourne | Comment il est lancé | Port |
|---|---|---|---|
| **Godot 4.7** (`godot/`) : menu, carte, fil des interactions, inspecteur, pilotage | machine du joueur | `start.ps1` (`Start-Process` sur l'exécutable, `--path godot`) | client du port 8765 |
| **Moteur Python** (`python -m filets serve`) : monde, agents, horloge, appels aux IA | une seule boucle asyncio | `start.ps1`, dans la console courante | aucun avec Kafka ; 8765 en bus local |
| **API FastAPI** (`api.py`) : WebSocket `/` et `/ws`, REST `/api/…`, documentation `/docs` | dans le moteur (bus local) ou dans le service `bridge` (Kafka) | voir ci-dessus | **8765** (`127.0.0.1`) |
| **Service `indicators`** (`filets/services/indicators.py`) | processus Python séparé | `start.ps1`, une fenêtre PowerShell | aucun |
| **Service `store`** (`filets/services/store.py`) | processus Python séparé | `start.ps1`, une fenêtre PowerShell | aucun |
| **Service `bridge`** (`filets/services/bridge.py`) | processus Python séparé | `start.ps1`, une fenêtre PowerShell | 8765 |
| **Kafka** (`apache/kafka:3.8.0`, mode KRaft, un nœud, conteneur `filets-kafka`) | Docker | `docker compose up -d` | **19092** sur `127.0.0.1` (le 29092 reste dans le réseau Docker) |
| **Kafka UI** (`provectuslabs/kafka-ui`, profil `ui`) | Docker | `docker compose --profile ui up -d` (option `-Ui`) | **8080** sur `127.0.0.1` |
| **PostgreSQL 17 + pgvector** (`pgvector/pgvector:pg17`, conteneur `filets-postgres`, profil `data`) | Docker | `docker compose --profile data up -d postgres objects` | **19432** sur `127.0.0.1` |
| **Stockage objet MinIO** (image Chainguard, conteneur `filets-objects`, profil `data`) | Docker | idem | **19000** (API S3) et **19001** (console), sur `127.0.0.1` |
| **Ollama** : modèles de langage, modèle de décision `tev1`, plongements | application locale | `start.ps1` lance `ollama serve` s'il ne répond pas | **11434** |

Les ports de FILETS sont 19xxx pour que d'autres projets (Kafka 9092, PostgreSQL 5432) puissent tourner en même temps.
Identifiants de développement : PostgreSQL `filets` / `filets` (base `filets`), MinIO `filets` / `filets-secret` (seau `filets`,
créé au besoin par `S3Objects.open`).

```mermaid
flowchart LR
    G["Godot 4.7"]
    A["API 8765<br/>bridge ou moteur"]
    M["Moteur Python"]
    K[("Kafka 19092")]
    I["Service indicators"]
    S["Service store"]
    O["Ollama 11434"]
    P[("PostgreSQL 19432")]
    X[("MinIO 19000")]
    R["runs/id/"]
    H[("SQLite data/")]
    G <-->|"WebSocket et REST"| A
    A <-->|"statut, événements, commandes"| K
    M <-->|"événements, commandes, statut"| K
    K -->|"événements"| I
    I -->|"indicateurs"| K
    K -->|"événements et indicateurs"| S
    S --> P
    S --> H
    M -->|"appels aux IA"| O
    M -->|"RAG"| P
    M -->|"archive"| X
    M -->|"journal"| R
```

**Deux modes de transport** (`bus.kind`, `make_bus` dans `bus.py`) :

| | Bus local (`local`, défaut de `default.yaml`) | Kafka (`kafka`) |
|---|---|---|
| Transport | `LocalBus` : rappels en mémoire dans le processus | `KafkaBus` : `confluent-kafka`, topics `filets.*` |
| API | ouverte par le moteur lui-même | service `bridge` ; avec Kafka, `serve` n'ouvre pas l'API (`ws = … and bus.kind == "local"`) |
| Indicateurs | calculés dans le moteur (`IndicatorPublisher`) | service `indicators` |
| Historique | `python -m filets ingest` ou `batch` | service `store` |
| Usage | essais rapides, tests, `batch` | `start.ps1` par défaut |

Détail : [architecture.md](architecture.md), [uml/classes-infrastructure.md](uml/classes-infrastructure.md#1-le-salon-et-le-bus),
[uml/cas-utilisation.md](uml/cas-utilisation.md).

## A2. L'organisation du code

Racine du dépôt :

| Élément | Rôle |
|---|---|
| `filets/` | le moteur Python (paquet), détail ci-dessous |
| `filets/services/` | les trois services de la chaîne Kafka et leur socle `_common.py` |
| `godot/` | l'interface : `project.godot` (Godot 4.7), `main.tscn`, `scripts/`, `shaders/`, `fonts/`, `tests/` (scripts de test Godot) |
| `config/` | `default.yaml` et ses préréglages (§ A3) |
| `schemas/` | un schéma JSON par nature d'événement (`*.v2.json`), plus `envelope`, `command` et `status` : exportés par `python -m filets schemas` |
| `corpus/` | documents fictifs de la vallée (récits, comptes des marchés, coutumes) : la base du RAG |
| `analysis/` | requêtes d'analyse : `queries.sql` (SQLite), `queries_pg.sql` (PostgreSQL) |
| `tests/` | tests `pytest` (`helpers.py` : configuration rapide et lancement d'une partie) |
| `docs/` | documentation : `architecture.md`, `temps.md`, `peche.md`, `uml/` (classes, séquences, communication, cas d'utilisation, dictionnaire), `demo/` |
| `data/` | `history.db`, l'historique SQLite par défaut |
| `runs/` | un dossier par partie (§ B12) |
| `install.ps1`, `start.ps1`, `stop.ps1` (et leurs `.cmd`) | installation, démarrage, arrêt (§ A4) |
| `docker-compose.yml`, `requirements.txt`, `.env.example`, `godot.path` | conteneurs, dépendances Python, clés des API d'IA (jamais remplies dans le dépôt), chemin de Godot |

Le paquet `filets/`, regroupé par rôle (chaque rôle de la colonne de gauche est celui de l'en-tête du module) :

| Rôle | Module | Contenu |
|---|---|---|
| Monde | `world.py` | `World` : lacs, pêche, sorties, indices et mensonges, confiance, sanctions, patrouille, veillée, fin de saison, récit, commandes, état publié |
| | `lake.py`, `lakes.py` | `Lake` (croissance logistique, parcelles) ; description des lacs, parcelles, villages, vallée tirée au hasard |
| | `climate.py` | saisons de l'année, événements (sécheresse, tempête…), météo de chaque jour |
| | `rules.py` | types de règle votables (quota, réserve, repos, sorties, bateau), durées des sorties, mots du « quand » |
| | `profiles.py` | population : archétypes, villages, bateaux, `build_population`, `validate_custom` |
| Temps | `clock.py` | `SimClock` : temps simulé en jours, horizon local d'une décision, pause |
| | `control.py` | `GameControl` : pause, vitesse, arrêt (`checkpoint`, `guard`) |
| | `scheduler.py` | `SeasonScheduler` (file à événements d'une saison) et `Village` (veillée) |
| Agents et décisions | `agents.py` | `decide_plan`, `decide_catch`, `speak`, `ballot`, `ballot_election`, `debrief_villager`, `patrol_decision` |
| | `policies.py` | règles de chaque archétype (agents à règles et règle de repli) |
| | `routing.py` | système 1 ou système 2 (`reasons_to_think`, `outing_reasons`) |
| | `prompts.py` | invites, schémas de réponse, questions typées du modèle de décision |
| | `scripted.py` | faux LLM, sans clé ni GPU, pour développer et tester |
| Modèles | `llm.py` | `LLMRouter`, `OpenAICompatClient`, `SystemOneClient`, `ModelGate`, `RateLimiter`, lecture du JSON |
| Mémoire et RAG | `memory.py` | souvenirs de chaque agent (`MemoryStore`, `VectorMemory`, `MemoryBank`) |
| | `rag.py` | corpus, BM25, `Retriever`, `VectorRetriever`, lore |
| | `vectors.py` | plongements (`ollama`, `hash`) et `PgVectorStore` (PostgreSQL + pgvector) |
| Bus et événements | `bus.py` | `LocalBus`, `KafkaBus`, création des topics, reprise au dernier `run_start` |
| | `aio.py` | Kafka asynchrone (aiokafka) pour les services |
| | `events.py` | `EventFactory` (enveloppe, validation, publication), `Recorder` (journal) |
| | `schemas.py` | contrat : schémas des événements, des commandes (`COMMAND_TYPES`) et de l'état |
| Indicateurs | `indicators.py` | `IndicatorEngine` : calcul à partir des seuls événements |
| | `pipeline.py` | `IndicatorPublisher` : enveloppe, décalage, journal `indicators.jsonl` |
| Stockage | `store.py`, `pgstore.py` | historique des parties : SQLite, PostgreSQL (mêmes tables et mêmes vues) |
| | `objects.py` | stockage objet : `none`, `local`, `s3` ; archive de chaque partie |
| API et ligne de commande | `api.py` | `Hub`, `ApiServer`, routes REST et WebSocket |
| | `catalog.py` | catalogue du menu (limites, moteurs d'IA, flottes, génération de vallée) |
| | `config.py` | chargement YAML, `extends`, `--set`, `normalize` |
| | `engine.py` | `Engine` : le salon, `validate_request`, `build_game_config`, `preflight` |
| | `cli.py`, `__main__.py` | `python -m filets …` |
| | `console.py`, `bench.py` | affichage console ; banc `bench-reflexe` |
| Services | `services/bridge.py`, `services/indicators.py`, `services/store.py`, `services/_common.py` | un service Kafka chacun ; arguments et configuration communs |

Scripts GDScript (`godot/scripts/`) :

| Script | Rôle |
|---|---|
| `ws_client.gd` | client WebSocket (`WebSocketPeer`), reconnexion toutes les 2 s |
| `main.gd` | scène principale : état reconstruit à partir des événements, barre de pilotage, fil, inspecteur, envoi des commandes |
| `start_menu.gd`, `menu_map.gd` | menu de démarrage et aperçu de la vallée |
| `world_view.gd` | carte de la vallée (eau, maisons, barques, bulles) |
| `chart.gd`, `legend.gd`, `art.gd` | courbes par saison, légende, palette et pions |
| `demo.gd` | lecteur de la vidéo de démonstration (rejoue un journal) |

Détail des classes : [uml/classes-monde.md](uml/classes-monde.md), [uml/classes-decisions.md](uml/classes-decisions.md),
[uml/classes-infrastructure.md](uml/classes-infrastructure.md), [uml/classes-godot.md](uml/classes-godot.md) ; variables :
[uml/dictionnaire.md](uml/dictionnaire.md#3-variables-du-programme).

## A3. La configuration

Tout ce qui varie d'une partie à l'autre se règle dans la configuration, jamais dans le code.

| Couche | Où | Effet |
|---|---|---|
| 1. Base | `config/default.yaml` | toutes les clés et leurs valeurs par défaut |
| 2. Préréglage | `extends: <parent>.yaml` (`load_config`, `deep_merge`) | un préréglage ne redit que ce qui change ; les parents se suivent |
| 3. Options de la ligne de commande | `--agents`, `--villages`, `--seasons`, `--seed`, `--bus`, `--fast` (`build_cfg` dans `cli.py`) | surcharge la configuration |
| 4. `--set clé.sous.clé=valeur` | `set_dotted` ; la valeur est lue comme du YAML | surcharge, appliquée en dernier |
| 5. Normalisation | `config.normalize` | contrôles et valeurs dérivées (voir ci-dessous) |
| 6. Demande du menu | `build_game_config` (§ ci-dessous) | surcharge la base du moteur par les choix du joueur |

Ce que `normalize` fait : tire la vallée de la graine si `population.random` est vrai (`apply_random_valley`) ; remplace la
génération par la liste `population.custom` si elle existe (`validate_custom`, puis `fishers` et `rule_fraction` déduits de la
liste) ; calcule `lake.capacity_resolved` ; contrôle les bornes (villages de 1 à 8, lacs de 1 à 4, patrouilles de 0 à 4,
`economy.hold_fraction`, `travel_days`, `travel_cost`, `scenario.communication`, `scenario.council`) ; le décalage des départs se lit dans `time.departure_spread_days`
(voir la liste des clés retirées dans [temps.md](temps.md)).

**Préréglages** (`config/`) :

| Fichier | Rôle |
|---|---|
| `default.yaml` | base : 4 villages, 8 pêcheurs, faux LLM, bus local, BM25, SQLite |
| `baseline.yaml` | tous les agents à règles, sans LLM (`rule_fraction: 1.0`) |
| `no_comm.yaml` | communication interdite |
| `hamlet.yaml` | une veillée par village, avec son élu, le relais de l'ancien, les rencontres et les exclusions par rive |
| `drought.yaml` | sécheresse programmée (`scheduled_injections`) |
| `large.yaml`, `lakes.yaml`, `random.yaml` | grande vallée ; vallée à trois lacs ; vallée tirée de la graine |
| `ollama_fast.yaml` | Qwen 2.5 3B (grand) et 1,5B (petit), réflexion `rapide` |
| `ollama_open.yaml` | `ollama_fast` plus le modèle de décision `tev1` (niveau `reflexe`), réflexion `adaptive` |
| `ollama.yaml`, `groq.yaml` | grand modèle 7B local ; grand modèle sur Groq (clé `GROQ_API_KEY`) |
| `data.yaml` | `rag.backend: pgvector`, historique PostgreSQL, stockage objet S3 (MinIO) |
| `demo.yaml`, `demo_ia.yaml` | parties de démonstration (faux LLM ; vrais modèles) |

**Du menu à la configuration d'une partie.** Le menu Godot ne recopie rien du moteur : il se construit sur le catalogue
(`catalog.build_catalog`), envoyé à la connexion. Une demande `start_game` suit ce chemin :

```mermaid
flowchart TD
    D["default.yaml et extends"] --> N1["normalize"]
    C["flags et --set"] --> N1
    N1 --> B["base_cfg du moteur"]
    Q["demande start_game du menu"] --> V["validate_request"]
    V -->|"erreurs"| E["message au joueur, salon ouvert"]
    V -->|"valide"| F["build_game_config"]
    B --> F
    L["préréglage du moteur d'IA"] --> F
    F --> N2["normalize"]
    N2 --> CFG["cfg de la partie"]
    CFG --> U["used_models et preflight"]
    U --> W["World"]
```

1. `validate_request` (`engine.py`) contrôle la demande : saisons, graine, communication, conseil, patrouilles, route entre les
   lacs, part de poisson d'un bateau, fréquence des événements, chance, moteur d'IA, vitesse, réflexion, tours de parole,
   lacs (`validate_lakes`), population (`validate_custom`). Elle renvoie des messages en français ; `build_game_config`
   les regroupe dans `GameRequestError`.
2. `build_game_config` part de `base_cfg` (configuration, flags et `--set` du moteur) et ajoute : la composition
   (`population.custom`, ancien), le scénario, le climat, l'économie, les lacs choisis, l'arrêt à l'extinction ; si le moteur
   d'IA a un fichier (`LLM_OPTIONS`), il en prend les niveaux de modèles (`tiers`) et la réflexion ; le choix de réflexion
   du menu l'emporte. Puis `normalize`.
3. `used_models` ne retient que les modèles que la partie utilisera vraiment (niveaux portés par un pêcheur ou l'ancien à IA,
   plus `reflexe` s'il existe) ; `preflight` les vérifie (§ A5).

Moteurs d'IA du menu (`catalog.LLM_OPTIONS`) : `scripted` (faux LLM), `ollama_fast`, `ollama_open`, `ollama`, `groq`.
Le catalogue porte aussi les limites (`LIMITS`), les vitesses (`SPEEDS`), les flottes, les archétypes et la composition de base
(`base_population`). Pour la vallée générée : `generate_world` (§ B14).

Détail : [uml/dictionnaire.md](uml/dictionnaire.md#1-paramètres-de-configuration) (chaque clé),
[préréglages](uml/dictionnaire.md#112-les-préréglages-configyaml),
[uml/classes-infrastructure.md](uml/classes-infrastructure.md#6-configuration-catalogue-ligne-de-commande-et-banc-dessai).

## A4. Le démarrage

### Installation : `install.ps1`

Relançable sans risque. Dans l'ordre :

1. cherche un Python 3.10 à 3.13 (`-InstallMissing` installe Python 3.13 avec winget) et crée `.venv` ;
2. `pip install -r requirements.txt` ;
3. Docker : `docker compose pull kafka` (avec `-Data` : aussi `postgres objects`) ; sauté avec `-SkipKafka` ;
4. Ollama : télécharge `qwen2.5:3b` et `qwen2.5:1.5b` ; en plus `qwen2.5:7b` avec `-Quality`, `tev1:0.8b` avec `-Open`,
   `embeddinggemma` avec `-Data` ; sauté avec `-SkipOllama` ;
5. `python -m pytest -q` (sauté avec `-SkipTests`) ;
6. Godot : mémorise `-GodotPath` dans `godot.path`.

### Lancement : `start.ps1` (ou `start.cmd`)

Sans option, tout est lancé. Dans l'ordre :

```mermaid
flowchart TD
    V["1. .venv présent, port 8765 libre"] --> D["2. Docker prêt, ports 19092 19432 19000 19001 libres"]
    D --> O["3. Ollama : serveur, modèles"]
    O --> P["4. PostgreSQL et MinIO : docker compose --profile data"]
    P --> K["5. Kafka : docker compose up, broker prêt"]
    K --> S["6. Services indicators, store, bridge"]
    S --> G["7. Godot"]
    G --> E["8. Moteur : python -m filets serve"]
```

| Étape | Ce que fait `start.ps1` |
|---|---|
| 1 | échoue si `.venv\Scripts\python.exe` manque ou si le port 8765 est déjà écouté (il nomme le processus) |
| 2 | lance Docker Desktop s'il dort (attente jusqu'à 2 minutes) ; échoue, sans toucher à rien, si un port de FILETS est pris par autre chose qu'un conteneur `filets-*` |
| 3 | trouve `ollama`, lance `ollama serve` s'il ne répond pas sur `127.0.0.1:11434`, télécharge ce qui manque : `qwen2.5:3b`, `qwen2.5:1.5b`, plus `tev1:0.8b` (facultatif : s'il manque, les réflexes passent par Qwen 1,5B) et `embeddinggemma` (avec les données) ; profils `-OllamaProfile` : `open` (défaut), `fast`, `quality` (7B) |
| 4 | `docker compose --profile data up -d postgres objects`, attend `pg_isready` (30 s au plus), fixe la configuration à `config/data.yaml` (sauf `-Config` ou `-Auto`) |
| 5 | `docker compose up -d` (avec `-Ui` : `--profile ui`), attend le broker avec un `AdminClient` (jusqu'à 30 essais de 3 s) |
| 6 | une fenêtre PowerShell par service (`python -m filets.services.<nom> [--config …]`) ; les numéros de processus vont dans `.filets-services.pids` |
| 7 | lance Godot (chemin : `-GodotPath`, `GODOT_PATH`, `godot.path` ou le `PATH`), après un premier import `--headless --import` si `godot/.godot` n'existe pas |
| 8 | lance le moteur dans la console courante : `python -m filets serve --config <config> [--bus kafka] [--llm ollama_open] …` ; Ctrl+C l'arrête |

Options principales : `-Light` (moteur seul, faux LLM, ni Docker ni Ollama : le moteur ouvre alors l'API lui-même), `-Kafka`,
`-Ollama`, `-Data` (utiles avec `-Light`), `-OllamaProfile`, `-NoGodot`, `-NoEngine` (relance services et Godot sans toucher au
moteur), `-Ui`, `-Auto` (partie immédiate, `python -m filets run`, sans menu), `-Config`, `-Agents`, `-Villages`, `-Seasons`,
`-GodotPath`, et `-Extra` pour des arguments du moteur (`--set …`). Détail : [uml/dictionnaire.md](uml/dictionnaire.md#23-startps1-et-startcmd).

### Arrêt : `stop.ps1`

Lit `.filets-services.pids`, ferme chaque processus dont la ligne de commande contient `filets` (`taskkill /T /F`), ferme
aussi tout processus Python lancé par `-m filets` ou `-m filets.services.…`, puis exécute
`docker compose --profile ui --profile data down`. `-KeepKafka` laisse les conteneurs ; `-Purge` supprime en plus le volume
`kafka-data` seulement (jamais ceux de PostgreSQL et de MinIO).

### La ligne de commande : `python -m filets <commande>`

Implémentée dans `cli.py` (`main`).

| Commande | Fonction | Rôle | Options principales |
|---|---|---|---|
| `serve` | `serve` | le salon : le menu de Godot lance la partie | `--config`, `--set`, `--bus`, `--agents`, `--villages`, `--seasons`, `--seed`, `--fast`, `--llm`, `--no-ws`, `--ws-port` |
| `run` | `run_once` | une partie immédiate, sans menu | idem sans `--llm`, plus `--ws`, `--no-linger`, `--run-id` |
| `replay RUN_ID` | `replay` | rejoue le journal d'une partie, sans appel d'IA | `--speed` (0 : sans attente), `--ws`, `--no-linger` |
| `verify RUN_ID` | `verify` | contrôle le journal | `--config` |
| `batch` | `batch` | parties en série, une ligne de bilan par partie | `--config` (répétable), `--runs`, `--set`, `--agents`, `--seasons`, `--db` |
| `ingest [RUN_ID …]` | `HistoryStore.ingest_run_dir`, `ingest_pg` | range des parties de `runs/` dans l'historique | `--db`, `--pg` |
| `schemas` | `export_schemas` | écrit les schémas dans `schemas/` | |
| `query [fichier.sql]` | `sql_blocks`, `query_pg` | exécute les requêtes d'un fichier `.sql` sur l'historique | `--db`, `--pg` |
| `retrieval RUN_ID` | `retrieval_sample` | échantillon de décisions à annoter, puis précision de la récupération par source | `--sample` |
| `bench-reflexe RUN_ID` | `bench.run` | rejoue les appels du système 1 sur `tev1` et sur le grand modèle (vrais modèles) | `--limit`, `--port` |

`serve`, `run` et `batch` n'ont plus d'option `--mode` ; `batch` accepte `--bus local|kafka` (avec `kafka`, il attend le `run_end` du service d'indicateurs).

## A5. Le cycle de vie d'une partie

Le moteur est un **salon** (`Engine.serve` dans `engine.py`) : il attend qu'on lui demande une partie, la joue, puis revient
au salon. Les états publiés sur le sujet `status` sont `idle`, `starting`, `running`, `paused`, `ended`.

```mermaid
flowchart LR
    I["idle<br/>salon ouvert"] -->|"start_game"| S["starting<br/>validation, preflight"]
    S -->|"refus"| I
    S -->|"World.run"| R["running"]
    R -->|"pause"| P["paused"]
    P -->|"resume"| R
    R -->|"fin, stop, extinction"| E["ended"]
    E -->|"start_game"| S
    E -->|"new_game"| I
```

```mermaid
flowchart TD
    A["open_storage<br/>base, objets, corpus"] --> B["start : run_start,<br/>lake_update init"]
    B --> C["boucle des saisons"]
    C --> D["prepare_season<br/>débrief, élection, patrouille"]
    D --> F["SeasonScheduler.play"]
    F --> C
    C -->|"dernière saison ou arrêt"| G["finish : run_end,<br/>summary.json, archive"]
```

1. **Salon.** `cli.serve` crée le bus (`make_bus`), l'`Engine` (qui construit le catalogue) et, en bus local, l'API. `Engine.serve`
   attend que le consommateur de commandes ait sa partition (`wait_ready`), publie `idle`, puis lit les commandes toutes les
   0,1 s et republie l'état toutes les 2 s. Il traite `start_game`, `new_game` (retour à `idle`) et `generate_world`.
2. **Demande de partie.** `_play` publie `starting`, appelle `build_game_config` (§ A3), puis `_prepare` → `preflight` :
   variables d'environnement des API, Ollama répond (`/api/tags`), modèles présents (`tev1` absent : il est retiré, les réflexes
   passent par le petit modèle), chargement de chaque modèle en mémoire (`/api/generate` ou une question `/v1/systemone`),
   puis `check_storage` (PostgreSQL, modèle de plongement, stockage objet). Une erreur laisse le salon ouvert avec un message
   (`error`). Pendant cette préparation l'état est republié toutes les 1,5 s avec un `detail`.
3. **Création du monde.** `unique_run_id` donne `<AAAAMMJJ-HHMMSS>-n<pêcheurs>-s<graine>` (`batch` ajoute `-<config>` à la fin). `World.__init__` (`world.py`) crée
   `runs/<id>/`, écrit `config.json`, ouvre le journal (`Recorder`), construit la population (`build_population`), les lacs
   (`resolve_lakes`, `lake_parcels`), les villages, les bateaux, le moteur de récupération (BM25 ou pgvector) et le routeur
   d'IA (`LLMRouter`). Le salon règle la vitesse demandée puis appelle `World.run`.
4. **`run_start`.** `World.run` ouvre le stockage (`open_storage`), puis `start()` émet `run_start` (graine, lacs et parcelles,
   carte, agents, niveaux de modèles, empreinte de la configuration), le premier `lake_update` (`init`) et un premier souvenir
   par agent, et lance la tâche `_command_pump`.
5. **Saisons.** Pour chaque saison : `ctl.checkpoint()`, `prepare_season` (§ B9), puis `SeasonScheduler(self, saison).play()`
   (§ B7) qui rend la tâche du récit du narrateur (écrit pendant la préparation de la suivante).
6. **`run_end`.** `finish()` émet `run_end` (raison : `completed`, `stop`, `extinction`, `collapse` ou `erreur : …`), ferme le
   routeur, vide le bus, publie `ended`, écrit `summary.json`, ferme le journal, archive la partie (§ B12). Le salon publie alors
   `ended` avec le dernier état de la partie.
7. **Arrêt et nouvelle partie.** La commande `stop` demande l'arrêt (`GameControl.request_stop`) : `checkpoint` et `guard` lèvent
   `StopRun` et `World.run` termine proprement. Le lac à zéro arrête la partie tout de suite si `run.stop_on_extinction` ;
   `run.stop_on_collapse` l'arrête à la fin de la saison. Ensuite `start_game` en lance une autre (les commandes arrivées
   pendant la partie sont écartées), `new_game` revient au salon.

Détail : [uml/sequences.md](uml/sequences.md#a2-le-moteur-prépare-crée-le-monde-et-ouvre-la-partie),
[uml/sequences.md](uml/sequences.md#h-larrêt-dune-partie), [uml/classes-monde.md](uml/classes-monde.md#9-world--statut-et-commandes).

---

## B. Les flux

Les flux sont numérotés de B1 à B16. Les schémas sont courts ; le texte qui suit nomme les fichiers et les fonctions.

## B1. Les commandes du joueur vers le moteur

```mermaid
sequenceDiagram
    participant G as Godot ou script
    participant A as API (Hub)
    participant B as Bus
    participant W as Moteur
    G->>A: WebSocket ou POST /api/commands
    A->>A: REST : validate_command, 422 si refus
    A->>B: on_command, sujet commands
    B->>W: poll_commands
    W->>W: validate_command
    W-->>B: refus : sujet deadletter
    W->>W: handle_command applique
    W-->>B: événement injection
```

Les types de commande sont dans `schemas.COMMAND_TYPES` :

| Famille | Types | Reçues par |
|---|---|---|
| Interventions dans la partie | `drought`, `set_communication`, `set_visibility`, `announcement` | `World.handle_command` |
| Pilotage de la partie | `pause`, `resume`, `set_speed`, `stop` | `World._control_command` |
| Salon | `start_game`, `new_game`, `generate_world` | `Engine.serve` (sans objet pendant une partie) |

1. **Émission.** Godot envoie du JSON par `ws_client.gd` (`send`) ; un script peut faire `POST /api/commands`. La route REST
   (`api.create_app`) valide le corps (`Command`, puis `validate_command`) et répond 422 si la commande est refusée, 202 sinon.
   Le WebSocket (`Hub.handle_text`) ne contrôle que la présence du champ `type` : le contrôle de schéma se fait dans le moteur.
2. **Transport.** `Hub.dispatch` appelle `on_command`. En bus local : `LocalBus.send_command`, une file en mémoire. Avec Kafka :
   le service `bridge` envoie sur le sujet `filets.commands` (`aio.send`), et le moteur le lit dans un fil de `KafkaBus`
   (lecture « latest » : le salon n'annonce `idle` qu'une fois sa partition reçue).
3. **Lecture.** Pendant une partie, `World._command_pump` lit les commandes toutes les 0,05 s (`poll_commands`) ; au salon,
   `Engine.serve` les lit toutes les 0,1 s.
4. **Contrôle.** `World.handle_command` valide encore (`validate_command`). Une commande invalide est publiée sur
   `filets.deadletter` (avec ses erreurs) et ne fait rien. Une demande `start_game` est contrôlée à part par `validate_request`.
5. **Effet.** Chaque intervention effective est tracée par un événement `injection` (§ B11) ; une pause, une vitesse ou un arrêt
   qui change quelque chose aussi.

Détail : [uml/sequences.md](uml/sequences.md#a1-du-clic-jusquà-la-commande-reçue-par-le-moteur),
[uml/communication.md](uml/communication.md#a1-du-clic-jusquà-la-commande-reçue-par-le-moteur),
[uml/classes-infrastructure.md](uml/classes-infrastructure.md#2-lapi-http--websocket-apipy).

## B2. L'état du moteur vers le joueur

```mermaid
sequenceDiagram
    participant W as Engine ou World
    participant B as Bus
    participant H as Hub (API)
    participant G as Godot
    W->>B: publish_status, sujet status
    B->>H: push (bridge ou direct)
    H->>H: garde le dernier état, catalogue à part
    H->>G: WebSocket topic status
    G->>G: _on_status : menu, pause, qui réfléchit
    G->>H: GET /api/status (script)
```

1. **Production.** `Engine.status` (salon) et `World.status_payload` (partie) fabriquent l'état : `state`, `engine_id`,
   `run_id`, `speed`, `fast`, `paused`, `season`, `seasons`, `sim_label`, `thinking` (les agents dont une décision est en cours),
   `ai` (fournisseurs d'IA utilisés), `advised_speed`, `end_reason`, `error`, `detail`, `lobby`, `controls`.
   Le schéma est `schemas.STATUS`. Au salon (`idle`, `ended`) l'état porte aussi le catalogue du menu.
2. **Fréquence.** Au salon toutes les 2 s ; pendant la préparation toutes les 1,5 s ; pendant une partie toutes les 2 s
   (`_command_pump`), et à chaque changement : pause, vitesse, début de saison, début et fin d'une décision
   (`SeasonScheduler.think`).
3. **Transport.** Sujet `filets.status` (conservé une heure, car seul le dernier message compte). Le `bridge` le relit depuis
   le début du sujet.
4. **Relais.** `Hub.push` sépare le catalogue (message `catalog`) de l'état, garde le dernier état (`last_status`), puis le diffuse.
   À la connexion, un client reçoit : le catalogue, le dernier état, `hello` (nombre de messages d'historique), puis l'historique
   de la partie en cours (`Hub.attach`).
5. **Affichage.** `main.gd` (`_on_status`) montre ou ferme le menu selon l'état, fige l'horloge de la carte en pause ou quand
   des agents réfléchissent, et affiche qui réfléchit. Un script lit le dernier état avec `GET /api/status` (404 tant que le
   moteur ne s'est pas annoncé) et `GET /api/health`.

Détail : [uml/classes-infrastructure.md](uml/classes-infrastructure.md#2-lapi-http--websocket-apipy),
[uml/sequences.md](uml/sequences.md#a3-la-diffusion-de-run_start--services-api-godot).

## B3. Les événements

```mermaid
flowchart TD
    W["World"] --> E["EventFactory.emit"]
    E --> V{"validate_event"}
    V -->|"non conforme"| DL["sujet deadletter"]
    DL --> INC["événement incident<br/>schema_violation"]
    V -->|"conforme"| P["bus.publish events"]
    P --> J["Recorder.write<br/>events.jsonl"]
    P --> L["abonnés locaux :<br/>console, API, indicateurs"]
    P --> K["Kafka filets.events"]
    K --> C["services indicators,<br/>store, bridge"]
```

1. **Émission.** Tout fait du monde passe par `EventFactory.emit(type, payload, actor, sim_time)` (`events.py`). Elle construit
   l'enveloppe : `type`, `schema_version`, `event_id`, `run_id`, `seq`, `sim_time`, `sim_label`, `sim_text`, `season`,
   `processed_at`, `wall_clock`, `actor`, `payload`.
2. **Numérotation.** `seq` croît de 1 en 1 dans une partie ; `event_id` vaut `<run_id>-<seq sur 6 chiffres>`. Les événements
   d'une décision parallèle sont mis en attente (`EventFactory.defer`, identifiant provisoire `…-p<n>`) puis numérotés à
   `flush`, dans l'ordre de la file de l'ordonnanceur et non dans celui des réponses ; `World.heal_event_ids` corrige les
   références gardées sous l'identifiant provisoire.
3. **Validation.** `schemas.validate_event` contrôle l'enveloppe et le `payload` contre le schéma de sa nature (§ B1 pour les
   commandes). Un événement non conforme n'est jamais perdu en silence : il part sur le sujet `filets.deadletter`
   (`{event, errors}`) et un événement `incident` de type `schema_violation` le signale (pas de boucle : un `incident`
   refusé ne produit pas d'autre `incident`). Aucun consommateur de `deadletter` n'existe dans le dépôt : on le lit dans Kafka UI.
4. **Publication.** `bus.publish("events", ev, key=actor)` : `LocalBus` prévient ses abonnés (console, API, indicateurs) ;
   `KafkaBus` dépose le message dans le producteur (`acks=all`, idempotent) et prévient aussi ses abonnés locaux.
   Une seule partition pour `filets.events` : ordre total.
5. **Journal.** `Recorder.write` ajoute l'événement à `runs/<id>/events.jsonl`, écrit par le moteur lui-même, que Kafka tourne
   ou non. Le fichier est vidé sur disque toutes les 2 s environ (`_command_pump`) et à la fin de la partie.
6. **Consommateurs Kafka.** `indicators` et `bridge` se placent sur le dernier `run_start` du sujet (`last_run_start_offset`),
   sans groupe ; `store` lit en groupe `filets-store` (§ B12).

Les natures d'événements sont les schémas de `schemas/` (une par fichier) ; elles sont décrites dans
[uml/dictionnaire.md](uml/dictionnaire.md#événements-indicateurs-et-stockage) et [architecture.md](architecture.md).
Détail : [uml/classes-infrastructure.md](uml/classes-infrastructure.md#3-événements-et-indicateurs).

## B4. Les indicateurs

```mermaid
flowchart TD
    EV["événements"] --> P["IndicatorPublisher.on_event"]
    P --> IE["IndicatorEngine.ingest"]
    IE -->|"lake, norm, season_end, run_end"| SN["snapshot"]
    SN --> PUB["publish indicators"]
    PUB --> JL["indicators.jsonl"]
    PUB --> K["Kafka filets.indicators"]
    K --> H["bridge : Hub"]
    H --> G["Godot : _on_indicator"]
    G --> CH["cartes et chart.gd"]
```

1. **Calcul.** `IndicatorEngine.ingest` (`indicators.py`) ne lit que le flux d'événements : même résultat en processus, dans le
   service et pendant un rejeu. Il se règle sur `run_start` (capacité, pêcheurs) et ignore ce qui vient d'un autre run.
2. **Déclencheurs.** Un indicateur est rendu pour : un `lake_update` dont la cause est `catch` ou `injection` (déclencheur
   `lake`), un `norm_adopted` (`norm`), un `season_end` (`season_end`, le bilan de saison) et un `run_end` (`run_end`).
3. **Contenu.** Stock et part de la capacité (par lac avec plusieurs lacs), normes et règles en vigueur, indice de norme
   (accord, conformité), promesses, inégalité, incidents, appels et tokens par système, violations temporelles, obsolescence.
4. **Publication.** `IndicatorPublisher` (`pipeline.py`) enveloppe le résultat (`type: indicator`, `lag_s` : le décalage depuis
   la publication de l'événement source), le publie sur `indicators` et l'écrit dans `runs/<id>/indicators.jsonl`
   (`indicators_replay.jsonl` pour un rejeu).
5. **Où il tourne.** En bus local, dans le moteur (`Engine.pub`, `run_once`). Avec Kafka, dans le service `indicators`
   (`filets/services/indicators.py`), qui lit `filets.events` et publie `filets.indicators` via `aio.PublisherBus` ; démarré
   avant, pendant ou après la partie, il aboutit aux mêmes chiffres.
6. **Jusqu'à Godot.** Le `Hub` écarte les indicateurs d'un autre run et ceux déjà reçus (service relancé), puis les diffuse.
   `main.gd` (`_on_indicator`) remplit les cartes (stock, indice de norme, accord, conformité, promesses, incidents, appels,
   tokens, violations, obsolescence) ; `chart.gd` trace les courbes par saison (`chart.set_season`).

Détail : [uml/classes-infrastructure.md](uml/classes-infrastructure.md#3-événements-et-indicateurs),
[uml/classes-godot.md](uml/classes-godot.md#51-chart--les-courbes-par-saison).

## B5. Une décision d'agent

Une décision est l'appel d'un agent (IA ou règle) attaché à un **horizon** : il ne voit que ce qui s'est passé avant. Elle ne
prend aucun temps simulé. Le plan de saison, chaque sortie, chaque réplique, chaque bulletin suivent le même chemin.

```mermaid
flowchart TD
    Q["file du SeasonScheduler<br/>lot de décisions"] --> OB["World.observe<br/>à l'horizon"]
    OB --> MR["mémoire, RAG, carnet, règles"]
    MR --> RT{"routing : S1 ou S2"}
    RT -->|"S1"| PS["prompts : question typée"]
    RT -->|"S2"| PM["prompts : messages et schéma"]
    PS --> LR["LLMRouter.complete"]
    PM --> LR
    LR --> GT["RateLimiter, ModelGate,<br/>reprises"]
    GT --> PR["fournisseur : scripted, Ollama,<br/>API OpenAI, systemone"]
```

1. **Demande.** L'ordonnanceur inscrit une `Decision(agent, lag, make, then)` à son horizon (`SeasonScheduler.at`) ; le lot de
   décisions voisines tourne en parallèle (§ B7). `make` appelle `decide_plan`, `decide_catch`, `speak` ou `ballot` (`agents.py`).
   Un agent à règles ne fait aucun appel : il suit la règle de son archétype (`policies.py`) et émet son `decision`.
2. **Observation.** `World.observe(agent, horizon, purpose)` (`world.py`) construit ce que l'agent sait à l'instant `horizon` :
   estimation bruitée du lac (`Lake.observe`), historique, règles en vigueur, prises connues, indices, rumeurs, confiance,
   carnet, bateau et cale, règles de pêche qui le visent, météo. Rien de postérieur à l'horizon (exigence C6).
3. **Mémoire et RAG.** Mémoire personnelle (`agent.memory.retrieve`), souvenirs épinglés, corpus et lore
   (`retriever.search`), ou leurs versions asynchrones avec pgvector (§ B6). Ce qui est retrouvé est listé dans `retrieved` de
   l'événement `decision`.
4. **Aiguillage S1 / S2** (`routing.py`). Avec `llm.reflection: adaptive` (`prompts.is_adaptive`) : une décision de sortie va
   au **réflexe** (système 1) quand rien n'a changé depuis la précédente, au grand modèle (système 2) sinon
   (`routing.choose_outing_system`, `outing_reasons`, `agent.prev`). Le plan de saison, les répliques de la veillée et la route
   de la patrouille sont toujours du système 2 ; les bulletins de vote et d'élection sont du système 1 (le débrief aussi, avec
   le grand modèle en repli). Hors profil `adaptive`, toutes les décisions de sortie sont du système 2.
5. **Invites.** `prompts.py` : `catch_messages`, `speak_messages`, `reflex_messages` (texte) ou `reflex_system_one`,
   `ballot_system_one`… (question typée) ; schéma de réponse (`answer_schema`, `REFLEX_SCHEMA`), limite de tokens par nature.
6. **Appel.** `agents._ask_llm` prépare le `hint` (nature, schéma, graine stable par partie, agent, saison, nature et tour,
   `max_tokens`) et appelle `LLMRouter.complete(agent, niveau, nature, messages, hint)` (`llm.py`).
   Niveaux de modèle : `grand`, `petit`, `reflexe` (et `narrateur` s'il existe). Le routeur attend un point de passage
   (`GameControl.checkpoint` : rien ne part en pause), numérote l'appel (`<run>-c<n>`) et le confie au client du fournisseur.

| Fournisseur (`llm.providers`) | Client | Particularités |
|---|---|---|
| `scripted` | `ScriptedClient` (`scripted.py`) | faux LLM : règles bruitées, latences et dérives simulées ; jamais une conclusion scientifique |
| `ollama` | `OpenAICompatClient` | `POST /v1/chat/completions` ; schéma JSON imposé, graine respectée, `max_concurrency: 4` via `ModelGate` |
| `groq`, `openrouter`, `gemini`, `mistral`, `github` | `OpenAICompatClient` | API compatibles OpenAI, clé lue dans la variable `api_key_env`, limite `rpm` |
| `ollama_s1` | `SystemOneClient` | `POST /v1/systemone` : questions typées `choice`, `score`, `noul` ; réponse d'un ou deux tokens avec probabilités |

**Limites et reprises** (`OpenAICompatClient._complete`) : un limiteur de débit par fournisseur (`RateLimiter`, `rpm`) ; la file
`ModelGate` plafonne les requêtes simultanées d'un fournisseur local et les regroupe par modèle (un seul changement de modèle
par vague, plafond de série `max_streak`) ; un échec HTTP 429/500/502/503/504 ou de transport est réessayé jusqu'à
`llm.max_retries` fois avec une attente de 2^n secondes (30 au plus) ; un dépassement de `timeout_s` n'est pas réessayé ; un
refus 400 du mode de réponse fait reculer d'un cran : schéma JSON, puis JSON libre, puis rien.

Suite : contrôle des réponses et effet dans le monde.

```mermaid
flowchart TD
    R["réponse du modèle"] --> X{"extract_json"}
    X -->|"illisible, pas de réponse"| IN["incident<br/>unparseable ou no_response"]
    IN --> RF["réflexe si possible,<br/>sinon règle de repli"]
    X -->|"JSON"| BD["_bound : bornes,<br/>invalid_value"]
    BD --> DR["detect_drift :<br/>out_of_role, posture"]
    DR --> DE["événement decision"]
    RF --> DE
    LC["événement llm_call"] --> FL["flush dans l'ordre de la file"]
    DE --> FL
    FL --> TH["then : effet dans le monde"]
```

7. **Contrôle.** `_ask_llm` classe les dérives : statut non `ok` → incident `no_response` ou `quota` ; JSON illisible
   (`llm.extract_json`) → `unparseable` ; texte hors rôle ou posture d'assistant (`detect_drift`) → `out_of_role` ou
   `assistant_posture` (l'action est gardée). Les valeurs sont ramenées dans leurs bornes (`_bound` : `invalid_value` si l'écart
   dépasse l'arrondi). Les répliques : gabarit recopié ou redite → une seconde demande, puis silence (§ B9).
8. **Règle de repli.** Réponse inexploitable : le grand modèle est remplacé par le réflexe s'il existe (`reflex_usable`) ;
   sinon la règle de l'archétype décide (`policies`) et la décision est marquée `fallback: true` avec un incident. Si le modèle de
   décision tombe (`status: error`), il est mis de côté pour la partie et le petit modèle répond.
9. **Événements.** `LLMRouter.complete` émet `llm_call` (fournisseur, modèle, niveau, tokens, latence, statut, reprises, système
   `S1`/`S2`) et met à jour `Usage` (`by_tier`, `by_system`). L'agent émet `decision` (justification, valeur, `system`, `routing`,
   `tier`, `fallback`, `retrieved`, `used_event_ids`, horizon). Les appels du modèle de décision sont gardés dans
   `runs/<id>/s1_calls.jsonl` pour `bench-reflexe`.
10. **Effet.** L'ordonnanceur vide les événements en attente dans l'ordre de la file, puis appelle `then(résultat)` pour appliquer
    l'effet (ouvrir une pêche, placer une sortie, dire une réplique…).

Détail : [uml/sequences.md](uml/sequences.md#b-la-décision-de-prise-dun-pêcheur),
[b1](uml/sequences.md#b1-ordonnancement-et-observation--mémoire-et-rag),
[b2](uml/sequences.md#b2-le-choix-système-1-ou-système-2-et-lappel-du-modèle),
[uml/communication.md](uml/communication.md#b2-choix-système-1-ou-2-et-appel-du-modèle),
[uml/classes-decisions.md](uml/classes-decisions.md#3-modèles--routeur-clients-limiteurs),
[architecture.md](architecture.md) (§ 4, système 1 et système 2).

## B6. Mémoire et RAG

```mermaid
flowchart TD
    RM["World.remember"] --> MS["MemoryStore.add"]
    RM --> MW["événement memory_write"]
    MS -->|"pgvector"| PD["MemoryBank.pending"]
    AL["World.add_lore"] --> LO["Retriever.lore"]
    AL --> LE["événement lore_added"]
    CP["corpus/*.md"] --> RT["Retriever : passages"]
    SE["observe : requête"] --> BM["BM25 en mémoire"]
    SE --> PG["pgvector : cosinus"]
    PG -->|"base tombée"| BM
```

1. **Ce qui est écrit.** `World.remember(agent, texte, nature, importance, …)` ajoute un souvenir daté (temps simulé) à la mémoire de
   l'agent (`MemoryStore.add`) et émet `memory_write`. Les engagements (promesse faite, accusation reçue) sont **épinglés** et
   remontent à chaque décision tant qu'ils sont d'actualité. Le **lore** (`World.add_lore`) : un moment marquant (promesse,
   accusation, mensonge établi, interdiction de pêche, promesse trahie) entre dans le RAG de cette partie, avec sa portée (la
   vallée ou un village), au plus `rag.lore_per_agent` par agent (`lore_added`).
2. **Où.** Par défaut en mémoire (`rag.backend: bm25`). Avec `rag.backend: pgvector` (`config/data.yaml`) : `VectorMemory`
   range aussi chaque souvenir dans PostgreSQL avec son vecteur (`MemoryBank`, table `rag_memories_<dim>`), le corpus dans
   `rag_chunks_<dim>`, le lore dans `rag_lore_<dim>` ; les documents sources du corpus vont au stockage objet
   (`corpus/<empreinte>/…`). Les écritures sont groupées : un souvenir attend dans `pending` et toute recherche commence par
   écrire ce qui attend. `VectorRetriever.open` vectorise le corpus une fois (l'empreinte du corpus rendu sert de clé).
3. **Corpus.** `corpus/*.md` (en-tête : identifiant, titre, `visible_to`, `sim_time`), découpé en paragraphes
   (`rag.Retriever`) ; chaque village sans registre écrit en reçoit un.
4. **Comment c'est retrouvé.**
   * souvenirs : score = récence (décroissance `memory.recency_decay_per_day`) + importance + pertinence, pondérés par
     `memory.weights`, au plus `memory.top_k` (`MemoryStore.retrieve`) ; la pertinence est BM25 (`rag.BM25`) ou, avec pgvector,
     la similarité cosinus calculée par la base (`PgVectorStore.search_memories`) ;
   * corpus et lore : `Retriever.search` (BM25) ou `VectorRetriever.asearch` (cosinus, seuil `rag.min_score`), au plus
     `rag.top_k` ; le lore de la partie concourt sur le même score ;
   * **horizon** : rien n'est retrouvé avant son instant (`t <= horizon`) ; **droits** : un passage n'est visible que des villages
     listés dans `visible_to`. Avec pgvector, ces filtres sont dans la requête SQL.
5. **Plongements.** `rag.embeddings` : `ollama` (`POST /api/embed`, `embeddinggemma`, 768 dimensions, sur le processeur,
   par lots, avec un cache par texte) ou `hash` (sac de mots haché, sans modèle, pour les tests).
6. **Repli.** Si la base ou le modèle de plongement tombe en cours de partie, `degraded` passe à vrai et BM25 en mémoire prend
   le relais (listes locales conservées) : aucune décision n'est privée de contexte. À la fin de la partie, le lore de ce `run_id`
   est effacé de la base ; le corpus fixe est gardé.
7. **Lecture externe.** `GET /api/runs/{id}/memories?q=…&agent=F01&until=12.5` interroge la mémoire collective par le sens
   (pgvector requis, sinon 501).

Détail : [uml/classes-decisions.md](uml/classes-decisions.md#4-mémoire-et-recherche-de-contexte-rag),
[uml/classes-decisions.md](uml/classes-decisions.md#5-vecteurs-et-base-pgvector-vectorspy),
[architecture.md](architecture.md) (§ 3 et § 6).

## B7. Le temps

```mermaid
flowchart TD
    AT["SeasonScheduler.at<br/>t, classe, clé"] --> Q["file : heapq"]
    Q --> PL["play : tête de file"]
    PL -->|"effet"| SH["show : horloge d'affichage"]
    SH --> EF["exécute l'effet"]
    PL -->|"décision"| RB["run_batch : lot"]
    RB --> PA["parallel : décisions ensemble"]
    PA --> FL["flush, ordre de la file"]
    FL --> TH["then, SimClock.local"]
    PL --> CK["checkpoint : pause, arrêt"]
```

1. **Principe** ([temps.md](temps.md)). Réfléchir ne prend pas de temps simulé ; agir en prend. Le temps simulé est un nombre de
   jours (`SimClock`, `clock.py`) ; une saison dure `time.season_days` (30).
2. **La file.** `SeasonScheduler.at(t, classe, identifiant, élément)` pousse `(t, classe, clé, ordre, élément)` dans un tas. À
   instant égal, la classe fixe l'ordre : `MONDE, LACS, PECHEURS, PATROUILLE, CONSEIL, FERMETURE, DECISION` (les décisions passent
   après tous les effets) ; la clé est tirée de la graine (`key`), le même ordre à chaque partie.
3. **Les éléments d'une saison.** À `t0`, l'effet `open_season` appelle `begin_season` puis inscrit : la phase `fishing open` à
   `fishing_open_day`, une `Decision` de plan par pêcheur à `fishing_open_day + offset_days` (jour de départ tiré dans
   `time.departure_spread_days`), la phase `fishing close` à `fishing_close_day`, la veillée à `assembly_day`, le repeuplement à
   `regrowth_day`.
4. **Boucle.** `play` : `checkpoint`, puis, si la tête est une décision, `run_batch` ; sinon `show(t)` (l'horloge d'affichage
   rejoint `t`), exécution de l'effet (attendu avec `GameControl.guard` s'il est asynchrone).
5. **Lots parallèles.** `run_batch` prend la première décision et les suivantes tant qu'aucun effet ne tombe entre elles : une
   suivante entre dans le lot si son horizon précède le plus proche des `t + lag` du lot, ou s'il est égal à celui de la première
   (`lag` : le plus court délai avant l'effet, 3 h pour une sortie, `OUTING_LAG`). Sinon elle attend : c'est une chaîne. `parallel` les lance ensemble
   (`asyncio.gather`, chacune sous `SimClock.local(horizon)`, dans la limite de `ModelGate`), puis vide les événements en attente
   dans l'ordre de la file (`EventFactory.flush`), jamais dans l'ordre des réponses : à graine égale et faux LLM, même journal.
6. **Ordre d'application.** `then(résultat)` s'applique décision par décision, dans l'ordre de la file, sous `SimClock.local`.
7. **Horloge d'affichage.** `show(t)` fait avancer `SimClock` à `sim_hours_per_second × vitesse` (jours simulés par seconde réelle),
   multiplié par `idle_speedup` quand rien ne se passe (`advance_wall`) ; `fast` (vitesse « max ») saute directement à l'échéance.
   Pendant une décision, `SimClock.now()` vaut son horizon (`SimClock.local`) : l'affichage ne change pas ce que le monde sait.
8. **Pause et vitesse.** `GameControl` (`control.py`) : `pause`, `resume`, `set_speed`, `set_fast`, `request_stop`. `checkpoint`
   bloque en pause et lève `StopRun` à l'arrêt ; la pause fige aussi les appels aux IA (le routeur appelle `checkpoint` avant
   et après chaque appel). La pause ne compte pas dans `processed_at` (`SimClock.wall_elapsed`).
9. **Qui réfléchit.** `SeasonScheduler.think` tient `World.thinking` à jour, publié dans l'état du moteur (§ B2).

Détail : [temps.md](temps.md), [uml/classes-monde.md](uml/classes-monde.md#13-horloge-et-pilotage),
[uml/classes-monde.md](uml/classes-monde.md#14-saison-file-dévénements-et-veillées),
[uml/sequences.md](uml/sequences.md#b1-ordonnancement-et-observation--mémoire-et-rag).

## B8. La saison de pêche

```mermaid
flowchart TD
    OP["open_season : climat, stock d'ouverture"] --> PL["decide_plan<br/>plan et première sortie"]
    PL --> OT["open_trip, go"]
    OT --> SO["start_outing : place la sortie"]
    SO --> LD["land_outing : retour,<br/>poisson sorti du lac, outing"]
    LD --> DC["decide_catch :<br/>report et sortie suivante"]
    DC --> SO
    DC -->|"plus de sortie"| FT["finish_trip : catch, sale"]
    FT --> IV["investigate, weigh_evidence :<br/>clue, lake_audit, lie_discovered"]
```

Spécification : [peche.md](peche.md).

1. **Ouverture.** `begin_season` (`world.py`) tire le climat (`Climate.begin` : saison de l'année, événement éventuel,
   météo de chaque jour), émet `season_start` (et `world_event`), prend l'instantané d'ouverture de chaque lac (`season_stock`) et
   applique les injections programmées (`scenario.scheduled_injections`).
2. **Plan.** À son jour de départ, chaque pêcheur décide son **plan de saison** (`decide_plan`, décision `plan`, toujours une
   réflexion, système 2, avec le modèle de son niveau, grand ou petit ; une règle pour un agent à règles) : total visé, lac, lieu, déclaration prévue, première sortie.
   `SeasonScheduler.planned` l'enregistre (`note_plan`), ouvre sa pêche (`open_trip`, qui crée un `Trip`) et place sa première sortie.
3. **Une sortie.** `World.start_outing` la place dans le temps : délai décidé (`quand`), durée courte (3 h) ou longue (7 h) de
   pêche, route vers un autre lac ajoutée à l'aller et au retour, pas de pêche de 21 h à 5 h (`fishing_start`), rien après
   `fishing_close_day` ni qui rentre après la veillée. La prise visée est un seul calcul, `World.outing_reach`, annoncé à l'IA et appliqué par le moteur : le moins de la cale d'une sortie
   (`cale_of`), de la part de la saison (`trip_left`, `hold_of`, réserve commune du lac : `economy.hold_fraction` du stock) et du poisson de la parcelle.
4. **Retour.** `land_outing` retire le poisson du lac à l'instant du retour (`Lake.take`, `lake_update` de cause `catch`), paie la
   route et émet `outing`.
5. **Déclaration et suite.** À chaque retour, une `Decision` (`decide_catch`, décision `catch`) déclare la sortie qui vient de
   finir (`report_outing`, événement `report` ; un écart d'au moins 0,05 t entre prise et déclaration est un mensonge gardé dans
   `world.lies`) et décide la suivante (quand, où, combien, courte ou longue) ou « plus cette saison ». Le système (S1 ou S2) est
   choisi par `routing.outing_reasons` (§ B5).
6. **Fin de pêche.** `finish_trip` émet le bilan de saison `catch` (prises, déclarées, sorties une à une, infractions) et la vente
   `sale`, garde la déclaration totale, enregistre la sortie pour les indices (`world.trips`) et met à jour la mémoire.
7. **Indices et enquête.** Le soir de la veillée (`open_assemblies`), `World.investigate` réunit les indices de la saison : relevés
   de la patrouille, barques vues rentrer par un voisin de la même zone, départs vus d'un interdit, train de vie, comptes du lac
   (`clue`, `lake_audit`). `World.weigh_evidence` pèse les indices sortie par sortie : l'ancien relate ce qu'ils établissent
   (`lie_discovered`). Il ne sanctionne pas : la confiance, chacun la juge (§ B9).
8. **Stock et interdits.** Un interdit de pêche sort en cachette ou reste à quai (`open_trip`). Le lac vide arrête la partie
   (`lake_update`, `run.stop_on_extinction`).

Détail : [peche.md](peche.md), [uml/sequences.md](uml/sequences.md#b3-le-plan-puis-la-boucle-sortie-retour-déclaration-décision-suivante),
[uml/classes-monde.md](uml/classes-monde.md#4-world--pêche-sorties-et-météo),
[uml/classes-monde.md](uml/classes-monde.md#5-world--indices-mensonges-confiance-et-sanctions).

## B9. La veillée

Avant la saison (entre deux saisons) :

```mermaid
flowchart TD
    PS["prepare_season"] --> DB["debrief :<br/>absents du dernier conseil"]
    DB --> EL["elect : un bulletin par pêcheur"]
    DB --> PP["plan_patrol : route du capitaine"]
    EL --> RP["election : élu du village"]
    PP --> PR["patrol_route"]
```

1. **Bilan des absents** (`World.debrief`, `agents.debrief_villager`) : les villageois qui n'étaient pas au dernier conseil
   en apprennent les décisions par l'ancien et jugent chacun leur confiance envers chaque pêcheur (une IA par le modèle de décision
   puis le grand modèle ; un agent à règles par `policies.trust_rule`).
2. **Élection** (`World.elect`, `agents.ballot_election`) : un bulletin par pêcheur pour l'élu de son village (question de
   système 1, ou `policies.elect_rule`) ; le moteur ne fait que compter les voix (événement `election`). Au conseil de la
   vallée ne siègent que l'ancien et un élu par village si `scenario.council` vaut `delegates`.
3. **Route de la patrouille** (`World.plan_patrol`, `agents.patrol_decision`) : si le conseil en a voté une, son capitaine (un agent
   à part) décide où aller et combien de jours (`patrol_route`) ; sinon `patrol_rule`.

Pendant la veillée (`SeasonScheduler.evening` et `Village`) :

```mermaid
flowchart TD
    OA["open_assemblies : indices,<br/>assembly_start"] --> PJ["prep_jobs : répliques préparées<br/>en parallèle"]
    PJ --> PK["pick : qui parle"]
    PK --> RD["redo : réplique périmée refaite"]
    RD --> SP["speak : post_utterance"]
    SP --> EF["utterance, proposal, support,<br/>promise, accusation, trust"]
    SP -->|"encore des répliques"| PJ
    SP -->|"plus personne"| BA["ballots : bulletins en parallèle"]
    BA --> CL["close_assembly à assembly_close_day"]
    CL --> NA["closing_vote, norm_adopted,<br/>sanctions, assembly_end"]
```

1. **Ouverture.** À `assembly_day`, `open_assemblies` réunit les indices et l'enquête de l'ancien (§ B8), puis crée une assemblée
   par groupe (`scenario.communication` : `valley` = le conseil de la vallée, `hamlet` = une par village, `none` = aucune) et émet
   `assembly_start`. En mode `hamlet`, avant cela ce même soir, `contacts` ont lieu (rencontres `encounter`, sur un lac ou au marché du lac, au plus `scenario.contacts` par pêcheur) puis `relay_to_delegates` (`delegate_relay` : l'ancien fait porter les faits d'ordre public à chaque élu) ; l'élu dit ensuite à sa veillée ce qu'il rapporte (`delegate_report`).
2. **Préparation.** Pour chaque village (les veillées de villages différents avancent de front), `Village.prep_jobs` demande la
   réplique de chaque participant qui a quelque chose à dire (`World.has_reason_to_speak`, `scenario.quiet_listeners`), au
   plus `scenario.assembly_rounds` répliques chacun. Ces décisions (`agents.speak`, système 2) partent ensemble.
3. **Orateur.** `Village.pick` : d'abord celui à qui l'on vient de s'adresser, puis ceux qui ont le moins parlé, puis la clé de la
   graine ; jamais deux fois de suite le même s'il reste quelqu'un d'autre de prêt. `Village.redo` fait refaire une réplique
   devenue périmée (on s'est adressé à son auteur, on l'a nommé ou accusé, une autre règle a concurrencé la sienne).
4. **Réplique dite.** `Village.speak` fait durer la réplique `time.speech_minutes` (20 minutes simulées) et appelle
   `World.post_utterance`, qui émet `utterance` puis ses effets : une **proposition** de règle (`proposal`, fusionnée avec une
   proposition proche du même type, ou soutenue), un **soutien** (`support`), une **promesse** (`promise`, épinglée en mémoire),
   une **accusation** (`accusation`), le **jugement** de confiance (`trust`), une proposition d'**interdire** ou de réautoriser
   un pêcheur (`sanction_proposal`) ou de voter une patrouille. Chacun retient ce qu'il a entendu (`memory_write`).
5. **Redites.** Pour les vrais modèles, une réplique qui en répète une déjà dite (`World.repeated_line`) est redemandée une fois
   au même modèle, puis le pêcheur se tait. Un message vide est un silence : le tour passe sans événement `utterance`.
6. **Bulletins.** Quand plus personne n'a de réplique prête, `agents.ballot` : chaque pêcheur à IA qui n'a soutenu aucune
   proposition choisit une proposition ou « aucune » (système 1), et vote pour ou contre chaque interdiction proposée.
7. **Clôture.** À `assembly_close_day`, `close_assembly` : `closing_vote` compte pour les autres la proposition la plus proche
   de ce qu'ils ont dit (sans appel d'IA) ; une proposition soutenue par au moins la moitié des pêcheurs présents (en mode `hamlet`, la veillée ne vote plus de règle de lac ni de large) devient une règle (`norm_adopted`), valable à la saison suivante ; `close_sanctions`
   décide les interdictions et la patrouille (`sanction_vote`, `sanction_result`, `ban`, `shore_ban` en mode `hamlet` : ses pêcheurs partout, la rive pour les autres, `patrol`) ; puis `assembly_end`.
8. **Les absents** apprennent la suite à la préparation de la saison suivante (étape 1 plus haut).

Détail : [temps.md](temps.md) (« La veillée »), [uml/sequences.md](uml/sequences.md#c-la-veillée-au-fil-de-leau),
[c1](uml/sequences.md#c1-la-boucle-de-préparation-et-de-parole),
[c2](uml/sequences.md#c2-les-bulletins-les-propositions-et-la-clôture),
[uml/classes-monde.md](uml/classes-monde.md#7-world--veillée-propositions-et-votes).

## B10. La fin de saison

```mermaid
flowchart TD
    RG["regrowth_day : phase regrowth"] --> ES["end_season"]
    ES --> IV["investigate, weigh_evidence"]
    ES --> LR["Lake.regrow : lake_update, lake_cells"]
    ES --> PO["promise_outcome, lore"]
    ES --> BL["bilan : entretien, souvenirs"]
    ES --> SE["season_end"]
    ES --> NR["narrate, en parallèle"]
    NR --> NA["narration"]
```

1. **Date.** `SeasonScheduler.regrowth` à `time.regrowth_day` (29,9), après la clôture de la veillée : phase `regrowth`, puis
   `World.end_season`.
2. **Repeuplement.** Chaque lac se repeuple une fois (`Lake.regrow`, croissance logistique corrigée du facteur de la saison de
   l'année et des événements ; `lake_update` de cause `regrowth`), puis le poisson se redistribue entre les parcelles
   (`lake_cells`).
3. **Bilans.** Pour chaque pêcheur : `promise_outcome` (promesse tenue ou non, et ce que la vallée en sait ; une trahison connue
   entre dans le lore), paiement des coûts de la saison (vie, entretien du bateau, patrouille si elle existe) et de la dette, souvenir du bilan. Puis `season_end` (stock,
   prises, déclarations, réputation, avoir, règles en vigueur), qui déclenche l'indicateur `season_end` (§ B4).
4. **Récit du narrateur.** `World.narrate` n'est pas un agent : un narrateur externe raconte la saison au joueur à partir des
   faits relevés dans le journal (`narrator_facts`). Avec un modèle (niveau `narrateur`, sinon `grand`), le récit est borné
   (800 caractères, phrases entières) et contrôlé : un nombre qui n'est pas dans les faits est redemandé une fois, puis la
   phrase est retirée ; sans modèle ou sans réponse, le récit reprend les faits. Événement `narration` (`source` :
   `narrateur` ou `faits`). La tâche ne bloque pas la préparation de la saison suivante.
5. **Suite.** La boucle de `World.run` passe à la saison suivante (`prepare_season`) ou à `finish` après la dernière.

Détail : [uml/sequences.md](uml/sequences.md#f-la-fin-de-saison),
[uml/communication.md](uml/communication.md#f1-la-fin-de-saison),
[uml/communication.md](uml/communication.md#f2-le-récit-du-narrateur),
[uml/classes-monde.md](uml/classes-monde.md#8-world--calendrier-saison-fin-de-saison-et-récit).

## B11. Les interventions du joueur

```mermaid
sequenceDiagram
    participant J as Joueur
    participant G as Godot (main.gd)
    participant A as API et bus
    participant W as World
    J->>G: bouton, liste ou champ de rumeur
    G->>A: type drought, set_communication, set_visibility ou announcement
    A->>W: _command_pump, handle_command
    W->>W: événement injection
    W->>W: effet : lac, mémoire, règles du jeu
    W-->>G: événements lake_update, memory_write
```

| Intervention | Commande Godot | Effet dans `World.handle_command` |
|---|---|---|
| Sécheresse | `{"type": "drought", "factor": 0.5}` (bouton « Sécheresse · stock ÷ 2 ») | `Lake.shock(factor)` sur chaque lac, `lake_update` de cause `injection`, un souvenir (`evenement`, importance 0,9) pour chaque pêcheur |
| Rumeur | `{"type": "announcement", "text": …}` | texte limité à 300 caractères ; ajouté à `world.rumors` ; un souvenir (`rumeur`, importance 0,8) pour chaque agent |
| Communication | `{"type": "set_communication", "value": "valley" ou "hamlet" ou "none"}` | `world.comm` : lu à l'élection et à l'ouverture de la veillée suivante |
| Déclarations publiques | `{"type": "set_visibility", "value": true ou false}` | `world.visible` : les déclarations sont connues de toute la vallée, ou du seul village |

1. Le clic part de `main.gd` (`_send`), suit le chemin de commandes du § B1, et la commande est lue par `_command_pump`.
2. `handle_command` émet d'abord l'événement `injection` (`injection_type`, `params`, `source` : `ui`, ou `scenario` pour une
   injection programmée dans `scenario.scheduled_injections`), puis applique l'effet.
3. **Effet sur les décisions.** Une rumeur est active pour la saison en cours et la précédente (trois au plus, les plus récentes
   d'abord, `World.active_rumors`) : elle figure dans chaque invite (`obs["rumors"]`) et compte parmi les raisons de passer au
   système 2 (`routing`). La sécheresse change le stock que les pêcheurs observent ensuite.
4. Les commandes de pilotage (`pause`, `resume`, `set_speed`, `stop`) suivent le même chemin et émettent `injection` quand elles
   changent quelque chose (§ B7).

Détail : [uml/sequences.md](uml/sequences.md#d-une-injection-du-joueur--la-rumeur),
[uml/communication.md](uml/communication.md#d-une-injection-du-joueur--la-rumeur),
[uml/classes-monde.md](uml/classes-monde.md#9-world--statut-et-commandes).

## B12. Le stockage

```mermaid
flowchart TD
    W["moteur"] --> RUN["runs/id/ : events.jsonl,<br/>config.json, summary.json"]
    IND["publisher d'indicateurs"] --> RUN2["runs/id/indicators.jsonl"]
    W -->|"fin de partie : archive_run"| OBJ[("stockage objet<br/>runs/id/")]
    K["Kafka"] --> ST["service store"]
    ST --> DB[("SQLite ou PostgreSQL")]
    RUN --> IN["ingest, batch"]
    IN --> DB
    DB --> AN["query : analysis/*.sql"]
```

| Où | Contenu | Écrit par |
|---|---|---|
| `runs/<id>/events.jsonl` | tous les événements de la partie, un JSON par ligne : source du rejeu et de `verify` | `Recorder` (moteur) |
| `runs/<id>/indicators.jsonl` | les indicateurs ; `indicators_replay.jsonl` pour un rejeu | `IndicatorPublisher` (moteur en bus local, service `indicators` avec Kafka) |
| `runs/<id>/config.json` | la configuration complète de la partie | `World.__init__` |
| `runs/<id>/summary.json` | raison de fin, saisons jouées, stock final, appels, tokens, latence, par niveau et par système | `World.finish` |
| `runs/<id>/s1_calls.jsonl` | invites réelles du modèle de décision, pour `bench-reflexe` | `LLMRouter.complete` |
| `runs/<id>/retrieval_eval.csv` | échantillon de décisions à annoter | `python -m filets retrieval` |
| `data/history.db` | historique SQLite (`storage.history: sqlite`, `output.history_db`) | service `store`, `ingest`, `batch` |
| PostgreSQL | tables `runs`, `events` (JSONB, index GIN), `indicators`, vues `v_catches`, `v_utterances`, `v_promises`, `v_norms`, `v_incidents`, `v_llm_calls`, `v_season_indicators` (mêmes noms dans les deux bases) ; et, pour le RAG, `rag_chunks_<dim>`, `rag_memories_<dim>`, `rag_lore_<dim>` | service `store` (`PgHistoryStore`), `ingest --pg`, `PgVectorStore` |
| Stockage objet (`storage.objects.kind` : `none`, `local`, `s3`) | `corpus/<empreinte>/*.md` et l'archive `runs/<id>/` (`events.jsonl`, `indicators.jsonl`, `config.json`, `summary.json`) | `VectorRetriever.open`, `archive_run` à la fin de `World.finish` |

1. **Journal d'abord.** Le moteur écrit lui-même `events.jsonl` : même si un service tombe, la partie est complète et rejouable.
2. **Historique.** Le service `store` (`filets/services/store.py`) lit `filets.events` et `filets.indicators` en groupe
   `filets-store`, écrit dans la base (SQLite ou PostgreSQL selon `storage.history`, `--db` ou `--pg`), valide la transaction,
   puis seulement valide sa position dans Kafka : une panne entre les deux fait relire quelques messages, que l'écriture
   idempotente ignore (`ON CONFLICT (event_id) DO NOTHING`). Sans Kafka : `python -m filets ingest [RUN_ID …] [--pg]`, ou `batch`.
3. **Archive.** À la fin de la partie, `archive_run` dépose les quatre fichiers dans le stockage objet ; une panne est signalée
   dans le journal du moteur, sans changer la partie.
4. **Analyse.** `python -m filets query analysis/queries.sql` (SQLite) ou `analysis/queries_pg.sql --pg` (PostgreSQL) exécute les
   requêtes numérotées du fichier et imprime les tables. Les vues évitent de dupliquer les données.
5. **Lecture REST.** `GET /api/runs`, `/api/runs/{id}`, `/api/runs/{id}/events?type=…` lisent `runs/` (`LocalRuns`).

Détail : [architecture.md](architecture.md) (§ 6), [uml/classes-infrastructure.md](uml/classes-infrastructure.md#4-stockage--historique-et-objets),
[uml/classes-infrastructure.md](uml/classes-infrastructure.md#5-services-du-mode-distribué-services).

## B13. Le rejeu, la vérification et les parties en série

```mermaid
sequenceDiagram
    participant CLI as replay
    participant J as events.jsonl
    participant B as Bus
    participant I as IndicatorPublisher
    CLI->>J: load_events
    CLI->>B: publish events avec replay
    B->>I: on_event
    I->>I: indicators_replay.jsonl
    CLI->>CLI: compare_indicators
```

**Rejeu** (`python -m filets replay RUN_ID`, `cli.replay`) : relit `runs/<id>/events.jsonl` et republie chaque événement avec
`replay: true` et `replayed_at`, sans aucun appel d'IA (le bus est créé sans consommateur de commandes). Le rythme suit
`processed_at / speed` (chaque attente plafonnée à 2 s ; `--speed 0` : sans attente). En bus local, l'`IndicatorPublisher` recalcule les
indicateurs dans `indicators_replay.jsonl` et `compare_indicators` les compare à `indicators.jsonl` (« IDENTIQUES » ou
« DIFFÉRENTS », code de sortie 0 ou 1). Avec Kafka, ce sont les services qui reçoivent les événements rejoués. `--ws` ouvre l'API pour
regarder le rejeu dans Godot (les commandes y sont ignorées).

**Vérification** (`python -m filets verify RUN_ID`, `cli.verify`) : contrôle chaque événement contre son schéma
(`validate_event`), l'ordre strict des `seq`, la monotonie du temps simulé, et rejoue le moteur d'indicateurs pour compter les
violations temporelles (information venue du futur). Code de sortie 0 si tout est conforme.

```mermaid
flowchart TD
    B["batch : configs x runs"] --> CFG["build_cfg : graine + k, fast, bus local"]
    CFG --> RO["run_once : partie sans affichage"]
    RO --> SU["summary.json, indicators.jsonl"]
    SU --> RW["une ligne par partie"]
    RO --> IG["HistoryStore.ingest_run_dir"]
    RW --> TB["tableau : moyenne et écart-type par configuration"]
```

**Parties en série** (`python -m filets batch --config a.yaml --config b.yaml --runs 5`, `cli.batch`) : pour chaque configuration et
chaque répétition k, fixe la graine à `graine + k`, force `time.fast` et le bus local, joue la partie (`run_once`, sans
affichage), lit `summary.json` et `indicators.jsonl`, range la partie dans l'historique SQLite (`--db`, défaut `data/history.db`),
puis imprime un tableau (stock final, indice de norme moyen, appels d'IA) par configuration.

Détail : [uml/sequences.md](uml/sequences.md#e-le-rejeu-dune-partie),
[e1](uml/sequences.md#e1-rejeu-avec-le-bus-local), [e2](uml/sequences.md#e2-rejeu-avec-kafka),
[architecture.md](architecture.md) (§ 3, « Pas de perte d'information »).

## B14. Flux annexe : la génération d'une vallée depuis le menu

```mermaid
sequenceDiagram
    participant M as Menu Godot
    participant A as API et bus
    participant E as Engine
    M->>A: generate_world avec paramètres
    A->>E: generate
    E->>E: generate_world : villages, pêcheurs, lacs
    E->>A: statut avec nouveau catalogue
    A->>M: catalog
```

Le menu demande une vallée (villages, pêcheurs, lacs, patrouilles, flotte, graine, ou tirage aléatoire par la seule graine) par la
commande `generate_world`. `Engine.generate` (au salon seulement : `idle` ou `ended`) valide les paramètres (bornes de `LIMITS`,
au moins un pêcheur par village, au moins un village par lac), appelle `catalog.generate_world` (mêmes paramètres, même graine : même
vallée), remplace `hamlets`, `base_population`, `lakes` du catalogue et republie l'état, qui porte le catalogue ; le `Hub` le
relaie à part. Un refus est dit une fois dans `error`.
Détail : [uml/sequences.md](uml/sequences.md#g-le-tirage-dune-vallée-depuis-le-menu).

## B15. Flux annexe : la lecture REST des parties

```mermaid
flowchart LR
    C["navigateur ou script"] --> API["API 8765"]
    API --> R["GET /api/runs,<br/>/api/runs/id, /events"]
    R --> F["runs/ : LocalRuns"]
    API --> M["GET /api/runs/id/memories"]
    M --> PG[("pgvector")]
    API --> S["GET /api/status, /catalog, /health"]
    S --> H["Hub : dernier état"]
```

L'API écoute sur `127.0.0.1` (réglable avec `api.host`) et n'a aucune authentification : elle peut lancer ou arrêter une partie
(`POST /api/commands`). CORS limité à `localhost` et `127.0.0.1`. Routes : `/api/health`, `/api/status`, `/api/catalog`,
`POST /api/commands`, `/api/runs`, `/api/runs/{id}`, `/api/runs/{id}/events`, `/api/runs/{id}/memories`. Les identifiants de
partie sont contrôlés (`RUN_ID`). Documentation essayable sur `/docs`.
Détail : [uml/classes-infrastructure.md](uml/classes-infrastructure.md#2-lapi-http--websocket-apipy).

## B16. Flux annexe : la vérification avant une partie (`preflight`)

```mermaid
flowchart TD
    UM["used_models"] --> KE["clé d'API présente ?"]
    KE --> TG["Ollama /api/tags"]
    TG --> MI{"modèles présents ?"}
    MI -->|"tev1 absent"| DR["niveau reflexe retiré"]
    MI -->|"autre absent"| ER["GameRequestError : ollama pull"]
    MI -->|"oui"| LD["chargement : /api/generate ou /v1/systemone"]
    DR --> LD
    LD --> CS["check_storage : PostgreSQL, plongements, objets"]
```

Avant de jouer, `engine.preflight` vérifie que les fournisseurs d'IA choisis répondent (un message clair vaut mieux qu'une partie
où tous les pêcheurs se rabattent sur leurs règles), charge les modèles locaux en mémoire (`keep_alive: 30m`) pour que la première
saison ne commence pas par des appels qui attendent le chargement, et contrôle PostgreSQL, le modèle de plongement et le stockage
objet s'ils sont demandés. À chaque étape, `progress` publie un `detail` dans l'état du moteur (§ B2).

---

## Ce que ce document ne couvre pas

* Les règles de décision de chaque archétype (`policies.py`), le détail des invites (`prompts.py`) et du calcul des indices
  (`World.investigate`) : voir [uml/classes-decisions.md](uml/classes-decisions.md) et [peche.md](peche.md).
* Le dessin de la carte et le menu côté Godot : [uml/classes-godot.md](uml/classes-godot.md).
* La vidéo de démonstration (`docs/demo/`, `config/demo*.yaml`, `godot/scripts/demo.gd`).
