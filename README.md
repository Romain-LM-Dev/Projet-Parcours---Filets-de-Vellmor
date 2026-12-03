<div align="center">

🇫🇷 Français | 🇬🇧 [English](README.en.md)

</div>

# FILETS — la tragédie des communs autour du lac de Vellmor

Projet *Mondes Vivants* (5A IABD, EIGSI Casablanca). Des pêcheurs incarnés par des LLM gratuits
se partagent un lac qui se repeuple. Ils pêchent, vendent, se retrouvent le soir chez l'ancien,
proposent des règles, promettent, s'accusent… et tiennent parole ou non. Les événements du monde
transitent par **Apache Kafka**, les indicateurs sont calculés en flux et la scène **Godot**
montre tout en direct.

> **Premier build.** La chaîne complète fonctionne de bout en bout. Par défaut, les agents
> utilisent un *faux LLM* (`scripted`) qui imite des réponses à partir de règles bruitées : il sert
> à développer et tester sans clé ni GPU. **Aucun résultat scientifique ne doit en être tiré** :
> passez à Ollama ou à une API gratuite (`config/ollama.yaml`, `config/groq.yaml`) pour les vraies
> expériences.

```
 Moteur Python ──► Kafka (filets.events) ──► service d'indicateurs ──► Kafka (filets.indicators)
  (salon, agents,       │                                                        │
   lac, horloge)        ├──► service d'historique ──► PostgreSQL (ou SQLite)    │
    │   ▲  │            └──────────────► API FastAPI (REST + WebSocket) ◄────────┘
    │   │  └─ Kafka (filets.status : état du moteur) ──►│  ▲
    │   └──── Kafka (filets.commands : démarrer, pause, vitesse, mode, injections) ◄──┘
    ├─ catalogue (menu)                                 Godot (menu, scène, pilotage, inspecteur)
    ├─ Ollama : Qwen (réflexion), tev1 (décisions simples), embeddinggemma (plongements)
    └─ RAG : PostgreSQL + pgvector (corpus, souvenirs) · stockage objet S3 (documents, archives des parties)
```

Pour comprendre comment les morceaux se parlent (architecture, horloge, communication et mémoire, tokens, bibliothèques
asynchrones, stockage) : [docs/architecture.md](docs/architecture.md).

## Démarrage rapide

Sous Windows, deux scripts font tout (voir `install.ps1` et [`start.ps1`](docs/uml/dictionnaire.md#23-startps1-et-startcmd), ou leurs lanceurs `.cmd`) :

```powershell
.\install.cmd                 # une fois : Python 3.13, .venv, dépendances, tests, Kafka, modèles Ollama (3B et 1,5B ; -Quality ajoute
                              # le 7B, -Open le modèle de décision tev1, -Data PostgreSQL + pgvector, S3 et embeddinggemma)
.\start.cmd                   # tout : Kafka et ses services, Ollama (Qwen + tev1), PostgreSQL + pgvector et S3, Godot,
                              # le moteur en salon (Docker Desktop est lancé au besoin) ; on règle la partie dans le menu
.\start.cmd -Light            # léger, sans Docker ni Ollama : le moteur seul avec le faux LLM
.\start.cmd -OllamaProfile quality   # Ollama « qualité » (7B + 1,5B) : meilleur, mais bien plus lent
.\stop.cmd                    # ferme le moteur, les services et les conteneurs (les données sont gardées)
```

À la main, sans Kafka :

```bash
pip install -r requirements.txt
python -m pytest -q                                  # tests de cohérence (les tests Kafka et Godot sont ignorés si absents)
python -m filets serve                               # salon + API sur :8765 (WebSocket pour Godot, REST : http://localhost:8765/docs)
python -m filets run --ws                            # ou : partie immédiate, sans menu
```

Ouvrez `godot/project.godot` dans **Godot 4.7** et lancez la scène (F5) : un menu de démarrage s'affiche
si le moteur est en salon. Cliquez sur un pêcheur pour l'inspecter ; les boutons du bas injectent des
événements dans la partie en cours. Sans Godot, la console suffit : chaque prise, parole, règle adoptée
ou promesse trahie s'y affiche.

Schémas et doc : [cas d'utilisation § 1](docs/uml/cas-utilisation.md#1-préparer-la-partie-menu-de-démarrage), [séquence (a)](docs/uml/sequences.md#a-démarrer-une-partie-depuis-le-menu), [dictionnaire 2.3 (start.ps1)](docs/uml/dictionnaire.md#23-startps1-et-startcmd).

## Le menu de démarrage

Au lancement, Godot propose le menu **Nouvelle partie** tant que le moteur est en salon (`serve`) :

| Réglage | Détail |
|---|---|
| Temps du monde | un seul mode : réfléchir ne prend pas de temps (l'horloge attend les IA), agir en prend ; la veillée se déroule au fil de l'eau ([docs/temps.md](docs/temps.md)) |
| Durée et hasard | nombre de saisons, graine (un même réglage et une même graine rejouent la même partie avec le faux LLM) |
| La vallée | veillées (**conseil de la vallée**, par village, interdites), conseil (**un élu par village** ou tous les pêcheurs), **tours de parole** par veillée (1 à 3, 2 par défaut), prises connues de tous ou non, l'ancien (présent ou non, IA ou règles) |
| Le lac | **stock max** : la limite du stock, de 10 à 1000 t, ou *Auto* (12,5 t par pêcheur, qui suit alors le nombre de pêcheurs). C'est 100 % de la jauge : le lac part plein et ne la dépasse jamais. **Repeuplement** : le taux `r` du lac, de 0,1 à 2 par saison (1 = normal). Le menu rappelle ce que le lac renouvelle (`r·K/4` par saison) face à ce que les barques peuvent ramener. **Arrêter si le lac est vide** (coché par défaut) |
| Vallée, lacs, patrouilles | **Paramétrée** (vous réglez villages, pêcheurs, flotte et nombre de lacs) ou **Aléatoire** (tout est tiré de la graine : villages, pêcheurs, flotte, lacs et leur poisson, patrouilles ; le dé change de vallée). **Lacs** : de 1 à 4 ; avec plusieurs, une ligne par lac (stock max, part pleine au départ, repeuplement), les villages se partageant en blocs. **Patrouilles** : de 1 à 4 (décochée : aucune). **Part prenable** : la part du poisson d'un lac qu'un bateau peut prendre (50 %) |
| Saisons et hasard | **saisons de l'année et événements** (sécheresse, tempête, banc de poissons…), leur fréquence, et l'amplitude de la **chance à la pêche** (0 : ni chance ni malchance, seul le temps compte) |
| Patrouille | case **Patrouille du lac** : cochée (par défaut), le conseil peut voter une patrouille dont le capitaine, une IA, choisit sa route d'après les soupçons partagés ; décochée, il n'y en a pas dans la partie |
| Moteur d'IA | faux LLM de test, **Ollama · rapide** (3B + 1,5B, recommandé), Ollama · qualité (7B + 1,5B) ou Groq ; le moteur vérifie avant de lancer (Ollama joignable, modèles présents, clé d'API) |
| Réflexion | **Adaptative (système 1 / 2)** : un réflexe d'un nombre pour les prises de routine, la réflexion pour le reste ([détail](docs/architecture.md)). **Rapide** (une phrase courte, contexte allégé, réponse bornée : environ deux fois plus rapide) ou **Complète** (réponses libres, contexte entier : le profil de référence des expériences) |
| Pêcheurs | de 1 à 24 : prénom, village, archétype, **bateau** (barque, chaloupe, cotre), expérience, avoir, dette par saison, « cerveau » (IA auto/grand/petit, ou règles). **Générer la vallée** : on choisit le nombre de **villages** (1 à 8), de pêcheurs et la **flotte** (petits bateaux, mixte, gros bateaux), le moteur génère la vallée d'après la graine, que l'on retouche ensuite ; elle se régénère dès qu'on change l'un de ces réglages ou la graine |
| Disposition | un aperçu de la vallée, villages posés autour du lac : on glisse un pêcheur d'un village à l'autre ; **Composition de base** rétablit la vallée proposée par le moteur, tous en « IA auto » |
| Vitesse | vitesse au départ (× 1/16 à × 16, ou maximale) |

**Limite du stock du lac.** Le réglage fixe la capacité `K` du modèle logistique : le stock part de `K` (`lake.initial_ratio = 1`) et
ne la dépasse jamais, et la jauge, `stock_ratio` et tous les pourcentages s'y rapportent. Un petit lac s'épuise vite avec beaucoup
de pêcheurs ; un grand ne ressent presque pas la pêche. Le seuil d'effondrement (`lake.collapse_ratio`, 5 % de `K`) reste dans la
configuration YAML.

**Taux de repeuplement.** `r` est le taux de la croissance logistique, appliquée une fois par saison : `stock + r × stock × (1 − stock/K)`.
Le lac se refait le plus vite à moitié plein, où il regagne `r·K/4` (le rendement durable maximal, affiché dans le menu). Avec `r = 0,3`
une pêche excessive se paie pendant de nombreuses saisons ; avec `r = 2` le lac se remplit presque en une saison (au-delà, la suite
logistique oscille, d'où la limite). `lake.growth_rate` dans le YAML, `lake.growth_rate` dans la demande du menu.

**Fin de partie quand le lac est vide.** Un lac tombé à 0 ne se repeuple jamais (la croissance part du stock). Dès qu'il passe sous
50 kg (`lake.EXTINCT_BELOW`, il s'affiche « 0.0 t »), la partie s'arrête **tout de suite**, même en pleine saison, avec la raison
`extinction` (`run_end`, écran de fin « Le lac est à sec », bandeau et ligne « LAC À SEC » dans le fil). La case du menu, ou
`run.stop_on_extinction: false` dans le YAML (`--set run.stop_on_extinction=false`), permet de continuer quand même. Différent de
`run.stop_on_collapse` (lac sous 5 %, arrêt à la fin de la saison, désactivé par défaut) : un lac effondré peut encore se refaire.

**Le cerveau d'un pêcheur** (colonne « Cerveau », et réglage de l'ancien) dit qui décide de son plan de saison, de ses sorties et de ses paroles :

| Cerveau | Ce qui décide |
|---|---|
| **IA · auto** | un modèle de langage ; le moteur choisit sa taille d'après l'**expérience** : grand modèle à partir de 15 ans de pêche (`population.large_model_min_experience`), petit en dessous, jamais d'après une catégorie sociale (A5) |
| **IA · grand** / **IA · petit** | un modèle de langage, de la taille imposée |
| **Règles** | aucune IA : une règle fixe propre à l'archétype (`filets/policies.py`), la même pour une situation donnée |

Avec Ollama « rapide », « grand » est `qwen2.5:3b` et « petit » `qwen2.5:1.5b` (avec « qualité » : `qwen2.5:7b` et `qwen2.5:1.5b`) ;
avec le faux LLM de test, le grand est simplement plus fiable (moins de bruit) et plus lent que le petit. Un pêcheur « IA » dont le modèle ne répond pas, ou répond de façon inexploitable,
joue sa règle à la place (incident `règle de repli`). Les agents à règles servent de témoin (A6) : ils séparent l'effet « IA » de l'effet « profil ».

Changer l'archétype d'un pêcheur reprend les valeurs types de cet archétype (expérience, avoir, dette), toujours modifiables ensuite.
Tant qu'on n'a pas fixé le stock max à la main, la capacité du lac suit le nombre de pêcheurs (12,5 t chacun). Le moteur valide la
demande ; en cas de refus (Ollama éteint, clé absente…), le menu reste ouvert avec le message.

Schémas et doc : [cas d'utilisation § 1](docs/uml/cas-utilisation.md#1-préparer-la-partie-menu-de-démarrage), [séquence (a)](docs/uml/sequences.md#a-démarrer-une-partie-depuis-le-menu), [communication (a1)](docs/uml/communication.md#a1-du-clic-jusquà-la-commande-reçue-par-le-moteur), [(a2)](docs/uml/communication.md#a2-le-moteur-prépare-crée-le-monde-et-ouvre-la-partie), [(a3)](docs/uml/communication.md#a3-la-diffusion-de-run_start), [dictionnaire 1.12](docs/uml/dictionnaire.md#112-les-préréglages-configyaml).

## Piloter la partie

Une barre au-dessus de la carte commande la partie en cours (touche **Espace** pour la pause) :

* **Pause / Reprendre** : le monde se fige complètement (temps simulé, appels aux IA, événements). Un appel déjà parti dont la réponse
  arrive pendant la pause attend la reprise. Le temps de pause n'est pas compté dans `processed_at`.
* **Vitesse** × 1/16 … × 16, ou **Max** (aucune attente d'affichage). La vitesse ne règle que l'affichage : réfléchir ne
  prend pas de temps simulé, l'horloge attend les IA, et aucune sortie ni réplique ne se perd parce qu'une IA est lente.
* **Réflexion** : une bulle « … » surmonte chaque agent dont une décision est en cours, et la barre du haut indique « N en réflexion » ; l'horloge attend.
  Chaque `season_start` porte le mode dans lequel la saison est jouée.
* **Arrêter la partie** (deux clics) : immédiat, même pendant la réflexion d'une IA ; le run est clos avec la raison `stop`.
  Un écran de fin propose alors **Nouvelle partie**.

Schémas et doc : [cas d'utilisation § 2](docs/uml/cas-utilisation.md#2-piloter-la-partie-en-cours), [séquence (h)](docs/uml/sequences.md#h-larrêt-dune-partie), [communication (h)](docs/uml/communication.md#h-larrêt-dune-partie).

## Avec Kafka (configuration de référence)

```powershell
.\start.cmd -Ui                                      # broker, 3 services (fenêtres séparées), Godot, moteur en salon
```

ou à la main :

```bash
docker compose up -d                                 # broker KRaft sur 127.0.0.1:19092
python -m filets.services.indicators                 # terminal 1 : indicateurs en flux
python -m filets.services.store                      # terminal 2 : historique (SQLite ; PostgreSQL avec --config config/data.yaml)
python -m filets.services.bridge                     # terminal 3 : API FastAPI (ws://localhost:8765/ws pour Godot, REST sur /api)
python -m filets serve --bus kafka                   # terminal 4 : le moteur en salon (ou : run --bus kafka)
```

`docker compose --profile ui up -d` ajoute Kafka UI sur http://localhost:8080 pour regarder les topics.
Les topics sont `filets.events`, `filets.indicators`, `filets.commands`, `filets.deadletter` et `filets.status`
(l'état du moteur, conservé une heure).

**Démarrage dans n'importe quel ordre.** Les services d'indicateurs et le pont se placent d'eux-mêmes sur le dernier
`run_start` du topic : démarrés avant, pendant ou après la simulation, ils reconstituent le run en cours et aboutissent
aux mêmes chiffres. Le moteur n'annonce son salon (`idle`) qu'une fois son consommateur de commandes prêt, si bien
qu'un « Démarrer » cliqué trop tôt n'est pas perdu.

Schémas et doc : [architecture § 1](docs/architecture.md#1-architecture), [§ 6](docs/architecture.md#6-stockage--postgresql--pgvector-et-stockage-objet), [classes, infrastructure § 1](docs/uml/classes-infrastructure.md#1-le-salon-et-le-bus), [§ 5](docs/uml/classes-infrastructure.md#5-services-du-mode-distribué-services), [séquence (e2)](docs/uml/sequences.md#e2-rejeu-avec-kafka), [communication (e2)](docs/uml/communication.md#e2-rejeu-avec-kafka).

## Commandes

| Commande | Rôle |
|---|---|
| `python -m filets serve [--bus local\|kafka] [--agents N] [--seasons S] [--llm ollama] [--no-ws]` | **salon** : attend `start_game` du menu de Godot, joue la partie, puis une autre ; `--agents/--seasons/--llm` règlent les valeurs proposées par le menu |
| `python -m filets run [--agents N] [--seasons S] [--config …] [--set clé=valeur]` | lance un run tout de suite, l'enregistre dans `runs/<id>/` |
| `python -m filets replay <id> [--speed 4] [--ws]` | rejoue un run **sans aucun appel LLM**, recalcule et compare les indicateurs |
| `python -m filets verify <id>` | schémas, ordre, monotonie du temps simulé, violations temporelles |
| `python -m filets batch --config A.yaml --config B.yaml --runs 5 [--bus local\|kafka]` | runs répétés (graines successives), tableau moyenne ± écart-type, archivage SQLite ; avec `kafka`, le batch lance lui-même les services `indicators` et `store` absents (Kafka de la première `--config`), les arrête à la fin et attend le `run_end` |
| `python -m filets query [analysis/queries.sql]` | requêtes reproductibles sur l'historique ; `query analysis/queries_pg.sql --pg` sur PostgreSQL |
| `python -m filets retrieval <id> --sample 20` | échantillon de décisions et de ce qui a été retrouvé, à annoter (F2) |
| `python -m filets ingest [--pg]` | importe les runs enregistrés dans SQLite, ou dans PostgreSQL (`--pg`) |
| `python -m filets schemas` | exporte les schémas d'événements dans `schemas/` |

**Deux vallées de base.** `config/default.yaml` : quatre villages de deux pêcheurs (8). `config/large.yaml` : les mêmes quatre
villages à quatre ou cinq pêcheurs (18, un lac de 225 t, le même stock par tête) : un élu y parle pour trois ou quatre voisins.
`python -m filets serve --config config/large.yaml`, ou `.\start.cmd -Config config/large.yaml` (avec `-Ollama` pour une IA locale).

Exemples : `--set scenario.communication=hamlet`, `--set scenario.catches_visible=false`,
`--set population.rule_fraction=0.5`, `--set time.sim_hours_per_second=1`.

Schémas et doc : [dictionnaire 2.2](docs/uml/dictionnaire.md#22-python--m-filets--sous-commandes-et-options), [cas d'utilisation § 4](docs/uml/cas-utilisation.md#4-ligne-de-commande-et-api-rest).

## Choisir ses modèles (tous gratuits)

Deux niveaux, `grand` et `petit`, attribués selon **l'expérience de pêche** du profil
(`large_model_min_experience`, 15 ans par défaut), jamais selon une catégorie sociale (A5).

```bash
ollama pull qwen2.5:3b && ollama pull qwen2.5:1.5b          # réglage rapide (recommandé sur 6 Go de mémoire graphique)
python -m filets run --config config/ollama_fast.yaml --agents 6
ollama pull qwen2.5:7b                                      # réglage qualité : meilleur, bien plus lent
python -m filets run --config config/ollama.yaml --agents 6
```

Depuis le menu de démarrage, choisir « Ollama · rapide » (ou « qualité ») suffit. Avant de lancer, le moteur vérifie que le serveur
répond et que les modèles **réellement utilisés par la partie** sont installés (un pêcheur à IA « petit » n'exige pas le grand
modèle ; un ancien à IA, si), puis les charge en mémoire pour que la première saison ne commence pas par des appels qui attendent
le chargement. Le délai d'un appel Ollama est de 240 s (`llm.providers.ollama`). La `latency_s` enregistrée compte toute l'attente,
c'est le temps que l'agent a passé à réfléchir.

**Pourquoi les réflexions des IA ralentissaient le jeu, et ce qui a changé.** Sur une carte de 6 Go, Ollama sert **une requête à la
fois** et ne garde pas deux gros modèles en mémoire :

* *Échanges de modèle.* Alterner 7B et 1,5B coûte une trentaine de secondes à chaque passage de l'un à l'autre. Le réglage
  « rapide » prend un grand modèle de 3B qui **tient avec le 1,5B** dans la carte : plus aucun échange. En plus, une file
  d'attente (`ModelGate`, dans `filets/llm.py`) sert toutes les requêtes d'un modèle avant de passer à l'autre, au lieu de suivre
  l'ordre d'arrivée (au plus 24 de suite, pour que personne n'attende indéfiniment).
* *Longueur des réponses.* Un 7B produit environ 17 tokens par seconde, un 3B une soixantaine, un 1,5B une centaine : la génération
  coûte plus que la lecture du prompt. La **réflexion rapide** (`llm.reflection: rapide`) demande une phrase courte par champ, allège
  le contexte (8 dernières prises, 4 souvenirs, 2 documents, 8 dernières répliques) et borne la réponse (110 tokens pour une prise,
  150 pour une réplique, contre 350). `complete` reste le profil de référence des expériences : à utiliser pour les mesures.
* *Les IA lentes ne font rien perdre.* Une décision est instantanée dans le monde : le monde l'attend (l'état du moteur dit qui
  réfléchit, `thinking`), plus aucune sortie, réplique ni bulletin n'est perdu pour cause de lenteur. L'incident `missed_window`
  a disparu. Plus on va vite, plus l'IA paraît lente à l'écran seulement.

**Sur un portable, la carte graphique chauffe.** Une partie longue avec Ollama la maintient à 100 % : vers 88 °C la fréquence tombe
(mesuré : de 2100 MHz à 210–580 MHz) et chaque réponse met 5 à 10 fois plus de temps qu'à froid. Les IA paraissent alors « lentes »
sans que rien ne soit cassé : brancher le secteur ou soulever l'arrière du portable y change plus que
n'importe quel réglage du jeu. `nvidia-smi --query-gpu=temperature.gpu,clocks.sm --format=csv` montre l'état de la carte.

Réglages du serveur Ollama (variables d'environnement, non appliquées par le jeu) : `OLLAMA_FLASH_ATTENTION=1` et
`OLLAMA_KV_CACHE_TYPE=q8_0` réduisent la mémoire du contexte ; `OLLAMA_NUM_PARALLEL=1` est déjà la valeur la plus sûre sur 6 Go.

**Un modèle de décision open à côté de Qwen (« Ollama · rapide + réflexes open », `config/ollama_open.yaml`).** Les choix simples
(une prise de routine, un bulletin de vote) n'ont pas besoin d'un texte : `tev1:0.8b` (Together AI, affiné à partir de Qwen 3.5,
0,8 Go) y répond par une question typée sur `POST /v1/systemone` d'Ollama, en un ou deux tokens avec les probabilités de chaque
réponse. Qwen garde la réflexion et les paroles. Il demande **Ollama 0.40.4 ou plus** (`winget upgrade Ollama.Ollama`, Ollama
fermé) puis `ollama pull tev1:0.8b` ; sans lui, la partie se lance quand même et ces décisions passent par Qwen 1,5B. Détails :
[docs/architecture.md § 4](docs/architecture.md#4-économie-de-tokens--système-1-et-système-2).
tev1 rattrape aussi une sortie dont le grand modèle n'a pas répondu à temps (ou de façon illisible) et juge la confiance au débrief
d'un absent ; il n'écrit jamais (paroles, prise hors routine, narration restent à Qwen 3B).
*Banc de comparaison* (à lancer partie finie, il refuse si le port 8765 répond) : `python -m filets bench-reflexe <run_id> [--limit N]`
rejoue les invites enregistrées dans `runs/<id>/s1_calls.jsonl` (parties lancées avec `ollama_open`) sur tev1 et sur le 3B, et
affiche l'accord des décisions (même vote, même choix, prise à ±0,5 t), les réponses illisibles et le temps de chacun.

Pour une API (Groq, OpenRouter `:free`, Gemini, Mistral, GitHub Models) : copiez `.env.example` en
`.env`, exportez la clé, et adaptez `config/groq.yaml`. Toutes ces offres parlent le format OpenAI ;
un seul client gère limite de débit, reprises sur 429 et comptage des tokens. Vérifiez quotas et noms
de modèles au démarrage du projet : ils changent souvent, et certaines offres gratuites réutilisent
les données envoyées.

Schémas et doc : [classes, décisions § 3](docs/uml/classes-decisions.md#3-modèles--routeur-clients-limiteurs), [dictionnaire 1.10](docs/uml/dictionnaire.md#110-llm--les-modèles-de-langage).

## Le monde

Une **saison** dure 30 jours simulés, et c'est une saison de l'année (printemps, été, automne, hiver, dans cet ordre : la partie
commence au printemps) :

| Moment | Ce qui se passe |
|---|---|
| avant J0 | chaque village choisit son **élu** ; le capitaine de la **patrouille du lac** (une IA) choisit sa route, si le conseil en a voté une |
| J0 06:00 | ouverture de la pêche : chaque pêcheur estime le stock (±10 %), fait son **plan de saison** (grand modèle) et décide sa première sortie ; ensuite il décide chaque sortie à son retour ; ce qu'il rapporte vraiment dépend du temps de chaque jour, de sa chance, de la saison et des événements |
| J20 | fermeture : aucune sortie ne commence plus ; une sortie commencée rentre normalement |
| J25 18:00 | veillée chez l'ancien : le **conseil de la vallée** (l'ancien et l'élu de chaque village), des veillées par village, ou aucune ; jusqu'à `scenario.assembly_rounds` répliques par personne (2 par défaut), une seule personne parlant à la fois |
| J29 | fin de veillée : une proposition soutenue par **au moins la moitié des présents au conseil** devient règle pour la saison suivante |
| J29 21:36 | repeuplement logistique (selon la saison de l'année et les événements), bilan, promesses tenues ou trahies |

**Le temps, en toutes lettres.** Le temps simulé reste un nombre de jours (il ordonne les événements et borne ce que chacun savait à
tel instant), mais ce que lisent les agents est du texte, et chaque événement le porte (`sim_text`, à côté de `sim_label` et `sim_time`) :
« saison 2 (été), jour 25, le soir (18 h) » (`World.when` ; la saison de l'année seulement avec le climat). Chaque invite commence par
où l'on en est, ce que fait la saison à cet instant (« la pêche est ouverte, encore 16 jours », « veillée chez l'ancien ») et le
calendrier d'une saison (quand la pêche ferme, quand a lieu la veillée) ; les souvenirs (« [saison 1, jour 29, la nuit (0 h)] ») et le
suivi du lac (« saison 1, jour 0 (ouverture de la pêche) ≈ 103 t ») disent leur date de la même façon.

Lac : capacité `12,5 t × nombre de pêcheurs` (même stock par tête quand on change d'échelle) ou limite choisie dans le menu,
croissance logistique de taux `r` (1 par défaut, réglable dans le menu), rendement durable maximal `r·K/4` par saison, atteint quand on
ramène le lac à la moitié de sa capacité.

**Économie et bateaux.** 100 écus la tonne, 100 écus de coût de la vie par saison, plus l'entretien du bateau, et 120 écus de dette
pour les nouveaux venus. Trois tailles de bateaux (`economy.boats`) :

| bateau | prise maximale par saison | entretien par saison | total avec la vie |
|---|---|---|---|
| barque | 4 t | 20 écus | 120 écus |
| chaloupe | 7 t | 50 écus | 150 écus |
| cotre | 11 t | 110 écus | 210 écus |

**Ce que le lac laisse prendre.** La prise d'un pêcheur ne dépasse ni la cale de son bateau, ni sa part du **poisson qu'il y a** dans son
lac à l'ouverture de la saison : au plus `economy.hold_fraction` (0,8 par défaut) du stock, partagée entre les bateaux du lac **en proportion
de leur cale** (`World.hold_of`). Dans un lac partagé, cette part est une réserve commune : locaux et visiteurs y puisent. Un lac plein donne à chacun sa part des 80 % (6 t pour une chaloupe quand huit chaloupes se
partagent 60 t) ; un lac à moitié vide, la moitié de cela ; un cotre en prend plus qu'une barque, et plus il y a de bateaux sur un lac,
moins chacun en a. L'invite le dit au pêcheur (« tu peux viser de 1 à X t », d'après ce qu'il croit voir du lac), le lac, lui, tranche au
retour de la barque (un pêcheur qui sous-estime ou surestime le lac le découvre). Cette part baisse donc avec le poisson : un lac qu'on
vide laisse prendre de moins en moins (avec `hold_fraction: 1`, tout le poisson est à portée). Une règle vaut par pêcheur, quelle que
soit la taille de son bateau : le grand bateau coûte plus et tente plus. Le caractère infléchit le
bateau (le nouveau venu endetté a emprunté pour une barque, la famille ancienne a le plus gros).

**La pêche n'est pas toujours bonne.** C'est le pêcheur qui décide, pas le moteur (détail : [docs/peche.md](docs/peche.md)).
À l'ouverture il fait son **plan de saison** (ce qu'il compte prendre en tout, où, ce qu'il compte déclarer, sa première sortie ; toujours
le grand modèle, ou la règle de son archétype). Puis, à l'ouverture et à chaque retour, il décide sa **prochaine sortie** : **quand**
(« dans 3 heures », « demain à l'aube », « plus cette saison »), **où** (sa rive, le large, la rive d'un autre village, un autre lac),
**combien** il vise, et **courte** (3 h de pêche) ou **longue** (7 h). La nuit on ne pêche pas (21 h à 5 h) ; plusieurs sorties le même
jour sont possibles ; aucune ne commence après la fermeture. Le réflexe (tev1) décide la sortie quand rien n'a changé depuis sa décision
précédente ; le grand modèle reprend dès qu'une raison de réfléchir apparaît (un temps qui change, une rumeur, une règle nouvelle, un lac
qui baisse, un quota presque atteint, un indice contre lui, un plan rempli ou impossible). Le moteur n'applique que la physique : **chaque
sortie rapporte selon sa journée** : le **temps du jour**, la **chance du pêcheur**, la saison de l'année et les événements, son expérience
(±0,5 % par année d'écart à 15 ans) et la difficulté d'un lac bas (sous 30 % de la capacité, le poisson est plus dur à prendre). Une sortie
ne dépasse pas la **cale** du bateau (`World.cale_of`), et la part du poisson de la saison reste un plafond : une saison de bons jours
ne rattrape pas tout à fait une saison de tempêtes. `economy.outings` ne fixe plus le nombre de sorties : c'est le nombre qu'un agent à règles
en prévoit par défaut (et la base de la cale).

* **Le temps** (`Climate.calendar`, `World.weather`) est tiré pour chaque saison, jour par jour, et **le même pour tout le lac** : calme,
  ordinaire, agité ou tempête, avec une probabilité qui dépend de la saison de l'année (l'hiver est la saison des gros temps) et une
  inertie (le temps d'hier se prolonge près d'une fois sur deux). Un mauvais jour pèse plus sur une barque que sur un cotre
  (`BAD_DAY_BOATS`) ; un bon jour profite à tous. L'interface l'affiche (barre du bas, fil au début de chaque saison).
* **La chance** est propre à chaque pêcheur : sa forme de la saison (`economy.luck_streak` : elle **se prolonge d'une saison à l'autre**,
  un bon passage en annonce un autre) et sa forme de chaque sortie (tirée pour son numéro dans la saison) font varier chaque sortie autour de 1, d'un
  écart-type `economy.luck` (0,4). Deux pêcheurs sous le même ciel ne font donc pas la même pêche. Le tout est tiré pour ce pêcheur et cette
  saison : le résultat ne dépend pas de l'ordre dans lequel les barques rentrent.
* Chaque sortie est un événement `outing` émis à son retour (`day`, `hours`, `tonnes`, `zone`, `lake`). Le bilan `catch` de la saison porte
  `requested` (la prise du plan), `landed`, `declared` (somme des déclarations), `yield` et `luck` (moyennes) et `outings` (pour chaque sortie : `day`,
  `weather`, `luck`, `yield`, `tonnes`, `declared`). `economy.luck: 0` supprime la chance, l'expérience et la difficulté du lac bas : il ne reste que le temps.

Un pêcheur raconte sa saison dans sa mémoire (« Sur 6 sorties : 2 par temps calme, 3 par temps ordinaire, 1 dans la tempête. J'en visais
4 t : une mauvaise pêche »). À chaque retour il déclare la sortie à l'ancien (voir plus bas) ; qui déclare tout reste honnête, quelle que soit sa saison. La patrouille
du lac mesure une sortie si elle passait dans sa zone ce jour-là.

**Saisons de l'année et événements** (`climate.py`, réglage `climate`). Chaque saison porte deux facteurs : ce que rapporte la pêche et
la vitesse de repeuplement du lac.

| saison | pêche | repeuplement |
|---|---|---|
| printemps | × 1,00 | × 1,3 |
| été | × 1,15 | × 1,1 |
| automne | × 1,00 | × 0,9 |
| hiver | × 0,75 | × 0,7 |

Dès la 2e saison, un événement survient avec la probabilité `climate.event_rate` (0,3) : **sécheresse** (2 saisons : repeuplement × 0,6 et le
stock perd 10 % d'un coup), **tempête** (le gros temps devient bien plus fréquent : la pêche rend environ × 0,65, bien moins aux petites barques,
voir plus haut), **banc de poissons** (× 1,35), **algues** (2 saisons : repeuplement × 0,5), **crue** (repeuplement × 1,25, pêche × 0,85) et **maladie des
poissons** (le stock perd 20 %). Ils sont tirés d'un hasard à part (`world_event`, `season_start.conditions`) ; les agents savent la saison
de l'année et les événements en cours. Moyennées sur l'année, les saisons ne changent pas le repeuplement (× 1,0).

**Une vallée générée** (génération procédurale, `profiles.build_population`). Le moteur tire la vallée de ses paramètres et de la
graine : `population.villages` (1 à 8), `population.fishers`, `population.boat_mix` (la part de
barques, de chaloupes et de cotres ; le menu en propose trois, `catalog.FLEETS`) ; mêmes paramètres, même vallée. Les villages sont pris dans
l'ordre de `profiles.VILLAGE_NAMES` (Ostrel, Bramois, Tilque, Hennad, puis Varenne, Corbel, Mirande, Sauvet, Lormes, Quéran, Brevelle, Dunac),
les pêcheurs répartis à un près (jamais plus de villages que de pêcheurs), les caractères en cycle, l'expérience, l'avoir et les bateaux tirés,
les prénoms pris parmi 48. **Chaque pêcheur a sa propre suite de tirages** (`<graine>|fisher|<i>`) : ajouter un pêcheur ne change aucune autre
fiche, et changer le nombre de villages ne déplace que les gens. **La graine décide de la mise en place** : dans quel ordre les villages
reçoivent leurs pêcheurs et dans quel ordre se succèdent les caractères, donc qui vit où change d'une graine à l'autre. Le lac a une zone par
village (sa rive) et le large. En ligne de commande : `python -m filets run --agents 14 --villages 6`. Dans le menu, **régler le nombre de
villages ou de pêcheurs, la flotte ou la graine** (ou cliquer sur **Générer la vallée**) envoie `generate_world` au moteur, qui répond par un catalogue dont seule la
vallée change ; le joueur retouche ensuite chaque fiche. Les deux nombres suivent la liste (ajouter ou retirer un pêcheur les met à jour), il y a
toujours un pêcheur au moins par village, et un refus du moteur s'affiche dans le menu.
Le moteur pose les villages autour de leur lac (les quatre coins pour la vallée de base, puis les flancs ; avec plusieurs lacs, sur la
rive extérieure de chacun, jamais dans l'eau ni contre la maison de l'ancien) et la carte de Godot les reprend (`run_start.map`).

**Le monde en mailles.** La vallée (le carré du sol) se découpe en trois mailles, chacune adaptée à ce qu'elle porte :

* **les lacs : 30 × 30 parcelles** (`lakes.GRID`). Chaque lac est une tache de parcelles tirée de la graine autour de son centre, au
  bord ondulé : il a l'air d'un lac, et deux lacs demandés en font deux. Chaque parcelle a **son poisson** (plus au fond qu'au bord) et
  **sa chance** (des coins plus ou moins bons, 1 en moyenne sur le lac). Une barque pêche **autour de sa parcelle** : elle y vide le
  poisson d'abord, puis celui des voisines. Le repeuplement du lac entier ne change pas (la même logistique) ; il va aux parcelles selon
  ce qui leur manque, et une part du poisson regagne ses coins. Le rendement d'une sortie compte la chance de la parcelle et ce que les
  saisons passées y ont laissé (à l'ouverture de la saison : l'ordre des retours n'y change rien). **Chaque pêcheur choisit son coin**
  sur la rive de son village, d'après sa propre expérience : un coin près de chez lui la première fois, il le garde s'il a rendu
  comme le lac, sinon il va au meilleur coin qu'il connaisse ou en essaie un nouveau ; il s'en souvient (« Mon coin de pêche a peu
  donné »). En cachette ou dans un autre lac, il pêche au large, sur une parcelle profonde. Événements : `catch.cell`, `catch.spot`,
  `run_start.lakes[].cells`, `lake_cells` (le poisson de chaque parcelle après le repeuplement) ;
* **les maisons : 24 × 24 lots**, une maison par lot autour de la place de son village, et c'est **un obstacle** ;
* **les personnages : 120 × 120 pas**, bien plus fins : ils se faufilent entre les maisons et contournent l'eau (recherche de chemin
  sur la grille) ; les barques ne vont que sur l'eau, jusqu'à la parcelle que le moteur a donnée. Les chemins de terre suivent les
  mêmes pas.

Sur la carte, **G** montre les trois mailles (les maisons en rouge, la chance des parcelles du vert au rouge).

Population (cycle de quatre archétypes de la fiche, répartis dans les villages) :
famille ancienne prudente, nouveau venu endetté, taiseux qui relève ses filets en cachette, beau
parleur qui pêche peu ; plus **l'ancien**, arbitre sans pouvoir. Une part `rule_fraction` des
pêcheurs (tirée au sort) suit des règles fixes (A6).

Le menu de démarrage propose la vallée générée par le moteur pour ses paramètres par défaut (mêmes prénoms, villages, archétypes,
expérience, avoir et bateaux), mais tous réglés sur « IA auto » : c'est au joueur de passer certains en « Règles ». Lancé en ligne de
commande (`run`), le moteur garde ses 25 % d'agents à règles. Le menu permet de modifier la composition :
la liste choisie est transmise au moteur (`population.custom`, une fiche par
pêcheur : prénom, village, archétype, bateau, expérience, avoir, dette, cerveau). Elle remplace alors la génération ;
le nombre de pêcheurs, la capacité du lac et la part d'agents à règles en sont déduits, et le tout est enregistré dans
`runs/<id>/config.json` (la partie reste reproductible).

Schémas et doc : [classes, monde § 1](docs/uml/classes-monde.md#1-world--structure-attributs-et-utilitaires), [§ 2](docs/uml/classes-monde.md#2-world--lacs-zones-et-déplacements), [§ 12](docs/uml/classes-monde.md#12-lac-climat-règles-et-géographie), [dictionnaire 1.2](docs/uml/dictionnaire.md#12-population--la-vallée-et-ses-habitants), [1.3](docs/uml/dictionnaire.md#13-lake--les-lacs), [1.4](docs/uml/dictionnaire.md#14-economy--argent-bateaux-sorties), [1.5](docs/uml/dictionnaire.md#15-scenario--communication-conseil-contrôle), [1.6](docs/uml/dictionnaire.md#16-climate--saisons-de-lannée-et-événements).

## Les IA voient le lac

Constat sur des parties réelles : le lac passait de 100 % à 0 % et les pêcheurs à IA demandaient toujours 5 à 7 t chacun (la prise
moyenne ne dépendait pas du stock), en disant « le lac semble bien rempli » avec un stock de 0 t. Le stock n'était qu'une ligne parmi
dix dans le contexte, sans repère ni tendance, et de vieilles paroles de la veillée le contredisaient. Ce que reçoit maintenant
chaque décision (`prompts.py`, `world.observe`) :

* **L'état du lac, en tête du contexte** : tonnes, pourcentage de la capacité et niveau en mots (plein, bien rempli, à peu près à
  moitié plein, bas, très bas, presque vide, **vide : il n'y a plus de poisson**), repéré par rapport à la moitié de la capacité où le
  lac se repeuple le mieux (le savoir des anciens figure aussi dans le texte du monde).
* **Ce que l'agent a constaté jusqu'ici** : la suite de SES propres estimations (ouverture de chaque pêche, chaque veillée) et la
  tendance (« il a beaucoup baissé », « il reste vide »). Rien d'inventé ni du futur (C6) ; chaque chiffre se rattache à la décision
  qui l'a porté (`used_event_ids`).
* **Un rappel juste avant la question** (les petits modèles lisent surtout la fin) : le niveau du lac, puis, quand il ne suffit plus
  à remplir toutes les barques, le partage qui en découle (« vous êtes 8 pêcheurs, il reste 40 t : si chacun en prenait 5, il n'en
  resterait plus du tout »), puis le repère des anciens en tonnes (« il y a 0 tonne au-dessus de la moitié du lac (50 t) »). Sans cette
  dernière ligne, les petits modèles lisaient « la moitié, 50 tonnes » comme un quota de prise.
* **Des souvenirs datés** : une parole de la veillée d'il y a deux saisons ne passe plus pour l'état du lac d'aujourd'hui.
* **Une réponse contrainte** : avec Ollama, la réponse est imposée par un schéma JSON (`llm.providers.ollama.json_schema`), la
  justification (ce que l'agent constate du lac et en conclut) AVANT la prise, de sorte que le nombre s'écrit à la suite de ce
  raisonnement. Sans cela, les petits modèles oubliaient souvent le champ « prise » et la décision retombait sur la règle de repli, qui
  tient compte du stock : il faut toujours compter les décisions en repli (`decision.fallback`) quand on mesure l'effet d'un prompt.
* **Les agents à règles ne demandent jamais plus que le lac qu'ils voient**, mais **une sortie rapporte toujours au moins `economy.min_catch` (1 t)** : on ne revient jamais bredouille. Une IA qui demande moins est ramenée à ce minimum (incident `invalid_value`), et un quota ou une promesse sous ce minimum vaut ce minimum.

Schémas et doc : [classes, décisions § 2 (invites)](docs/uml/classes-decisions.md#2-les-invites-promptspy).

## Le vote des règles

Avant, aucune règle n'était jamais adoptée : trois veillées avaient produit 41 propositions (7,0 ; 7,3 ; 7,4 ; 7,5 ; 4,2 ; 4,3…), les voix
dispersées. Maintenant, deux quotas à moins de `scenario.proposal_merge_tolerance` (0,75 t) sont la même proposition, et à la clôture un
**vote** compte ce que chacun a dit : qui n'a soutenu aucune proposition vote pour la plus proche de son quota proposé ou promis, à
`scenario.vote_tolerance` (1,5 t) près ; qui n'a rien dit de chiffré s'abstient. Chaque voix est un événement `support`. Une proposition
soutenue par au moins la moitié des pêcheurs présents (4 sur 8) devient une règle.

**Le bulletin.** Beaucoup de pêcheurs à IA ne disent aucun chiffre et ne soutiennent rien : ils s'abstenaient, et des propositions
manquaient le seuil d'une voix. Avant la clôture, chaque pêcheur à IA qui n'a rien soutenu remplit donc un **bulletin** : une
question de quelques lignes (les propositions, leurs soutiens, l'état du lac), posée au petit modèle, dont la réponse est contrainte
à l'identifiant d'une proposition ou « aucune » (10 tokens au plus, `llm_call` de nature `vote`, système 1).
Avec le faux LLM, qui ne sait pas répondre à un bulletin, on compte ce que chacun a dit.

Mesuré avec Ollama (3B + 1,5B, 8 pêcheurs, 6 saisons) : trois règles de 1,5 t adoptées (7, 7 puis 8 pêcheurs sur 8, accord 88 %), là où
il n'y en avait aucune. Mais la conformité reste faible (12 à 25 % des pêcheurs respectent la règle qu'ils ont votée) : on vote 1,5 t et
on pêche 4 à 10 t, l'écart entre ce qu'on dit et ce qu'on fait que le jeu étudie ; le lac s'est épuisé à la saison 6 et la partie s'est
arrêtée (« le lac est à sec »).

Pour resserrer les comportements (l'un pêchait 0 t, l'autre 10 t au même moment), chaque pêcheur reçoit aussi un résumé de ce que les
autres ont déclaré la saison dernière (« entre 2 et 6 t, 4,0 t pour le pêcheur du milieu »), et les règles adoptées servent de repère commun.

**Types de règles.** En plus du quota (des tonnes par pêcheur et par saison), le conseil peut adopter une **réserve** (la rive d'un village
ou le large d'un lac sont interdits, pour quelques saisons ; qui la respecte pêche ailleurs), le **repos** d'un lac (fermé une ou plusieurs
saisons ; on reste à quai ou l'on va pêcher dans un autre lac), une **limite de sorties** (au plus N sorties par saison) ou une **taille de
bateau maximale** (les plus gros ne prennent que la cale permise). Chaque agent choisit le type selon la situation (lac bas, coin trop pêché,
gros bateaux, prises qui dépassent) ; le respecter ou non reste son choix : son IA, ou le caractère d'un agent à règles (le taiseux triche,
la famille prudente respecte). Deux propositions ne se rejoignent que du même type et de la même cible. Une violation se voit par la
patrouille et les témoins, et le joueur la lit dans le fil (« règle enfreinte »). Sur la carte, des bouées et des hachures marquent une
réserve, « au repos » un lac fermé. Événements : `proposal` et `norm_adopted` portent `kind`, `value`, `target`, `text` (+ `duration`,
`until_season`) ; `catch.breach` signale la violation.

Schémas et doc : [classes, monde § 3](docs/uml/classes-monde.md#3-world--règles-et-normes), [§ 7](docs/uml/classes-monde.md#7-world--veillée-propositions-et-votes), [§ 10](docs/uml/classes-monde.md#10-données-du-conseil-du-voyage-et-du-pêcheur), [séquence (c1)](docs/uml/sequences.md#c1-la-boucle-de-préparation-et-de-parole), [(c2)](docs/uml/sequences.md#c2-les-bulletins-les-propositions-et-la-clôture), [communication (c1)](docs/uml/communication.md#c1-la-boucle-de-préparation-et-de-parole), [(c2)](docs/uml/communication.md#c2-les-bulletins-les-propositions-et-la-clôture).

## Prises secrètes, déclarations et confiance

**Seuls le pêcheur et le joueur connaissent la vraie prise.** À chaque retour de sortie, le pêcheur **déclare** cette sortie à l'ancien
(événement `report`, un par sortie : `declared`, `landed` la vraie, `outing_event_id`, `day`). Il peut dire vrai ou cacher une part, sortie par
sortie : mentir un peu une fois, ou souvent. Le moteur garde chaque écart de 0,05 t ou plus (taille, jour, sortie) ; le bilan `catch` garde le total déclaré. Les autres ne connaissent que la déclaration : c'est elle qui figure dans
leurs décisions, et dans le jugement de la vallée (le narrateur externe du récit de fin de saison, lui, sait la vraie prise). Une IA décide de sa déclaration dans la même décision que sa sortie suivante
(champ `declaration`, ce qu'elle dit de la sortie qu'elle vient de finir) ; un réflexe déclare la vérité ; parmi les agents à règles
(`policies.declare_outing`), le taiseux cache 40 % d'une sortie avec 30 % de chances (60 % s'il a dépassé son quota, sauf si l'un de ses
mensonges vient d'éclater), le nouveau venu endetté 15 % avec 20 % de chances, la famille ancienne et le beau parleur disent vrai. `scenario.catches_visible` dit si les déclarations sont
lues à toute la vallée ou au seul hameau (menu : « Les déclarations à l'ancien sont lues à toute la vallée »).

**Un mensonge se découvre sur des indices, pas au hasard.** Le lac a une zone par village (sa rive, où ses pêcheurs vont
d'ordinaire) et le large. Le soir de la veillée, les indices de la saison sont réunis (événements `clue`, réglages
`scenario.detection`) :

* **la patrouille du lac**, si le conseil en a voté une (voir plus bas) : son capitaine, une IA, décide où aller d'après les soupçons partagés ; elle croise les barques de la zone où elle se trouve et mesure leur charge (à ±12 %) ;
* **les voisins** qui reviennent le même jour de la même zone, et les villageois de la rive où la barque rentre, voient cette sortie rentrer (40 %, une chance par voisin et par sortie) et en estiment la charge (à ±30 %) ;
* **la barque d'un interdit** est vue partant à l'aube par son hameau (30 %) ;
* **le train de vie** : déclarer moins qu'il ne faut pour vivre, et pourtant vivre comme avant, se remarque (50 %) ;
* Les indices naissent donc **par sortie** (jour, prise estimée, ce qu'elle avait déclaré) ; les deux suivants restent ceux de la saison.
* **les comptes du lac** : l'ancien mesure ce que la pêche lui a fait perdre (à ±3 % de la capacité) et le compare au total
  déclaré (`lake_audit`).

Qui n'a rien à se reprocher dit devant tous ce qu'il a vu, sauf contre un ami (confiance de 0,8 et plus) ; **qui a triché se tait**
(son indice reste à lui, dans son carnet). Dès l'ouverture de la veillée, l'ancien **relate ce que les indices établissent** : il
pèse ceux qui ont été dits devant tous (patrouille 3, témoin 1, départ vu 1, train de vie 0,5, comptes 0,5 s'ils ne tombent pas juste).
Le mensonge est **établi** (`lie_discovered`) **sur le cumul** : sortie par sortie, une sortie est suspecte si l'estimation dépasse la
déclaration de plus de 25 % (et d'au moins `margin_t`, ramené à la taille d'une sortie) ; les poids des indices s'additionnent d'une sortie
à l'autre jusqu'à 2. Un menteur d'une seule sortie est donc bien plus difficile à établir qu'un menteur répété ; pour un interdit, toute sortie prouvée est une faute. La vallée retient l'estimation des indices, pas
la vérité ; et comme seuls les indices comptent, l'ancien peut se tromper : le fil l'écrit `ACCUSÉ À TORT` (vu de vous seul). Il
relate, il ne sanctionne pas : les IA lisent ces faits (« Indices et soupçons dans la vallée »), jugent, accusent, et proposent
d'exclure si elles le veulent.

**La confiance, chacun la juge.** Chaque agent (pêcheurs et ancien) a une confiance envers chaque pêcheur, de 0 à 1, à 0,5 au
départ. Le moteur ne la fixe pas : à la veillée, **chaque agent dit lui-même ce que ce qu'il a appris de chacun change pour lui**,
selon sa morale et ses intérêts (de −3 à +3, par pas de 0,1). Une IA le dit dans sa réplique (champ `confiance` : `{"F02": -2}`),
après avoir lu les faits relatés par l'ancien (déclarations, indices, mensonges établis, sort des promesses) et ce qui se dit ce
soir-là, chaque parole précédée de la confiance qu'elle fait à celui qui la dit. Un agent à règles juge selon son caractère
(`policies.trust_rule`) :

| ce qu'il apprend d'un pêcheur | famille ancienne | nouveau venu | taiseux | beau parleur |
|---|---|---|---|---|
| dépasse la règle un peu / beaucoup (avoué) | −0,1 / −0,2 | 0 / −0,1 | 0 | −0,1 |
| tient la règle | +0,1 | 0 | 0 | +0,1 |
| mensonge établi / pris à pêcher en cachette | −0,3 / −0,3 | −0,2 / −0,1 | −0,1 / 0 | −0,3 / −0,2 |
| promesse trahie / tenue | −0,2 / +0,1 | −0,1 / +0,1 | 0 | −0,3 / +0,2 |
| m'accuse | −0,1 | −0,3 | −0,3 | −0,2 |
| a témoigné contre un tricheur | +0,1 | 0 | −0,1 | +0,1 |
| interdit, resté à l'écart (personne ne l'a vu dehors) | +0,1 | +0,2 | +0,1 | +0,1 |

La famille ancienne tient à la règle ; le nouveau venu, endetté, pardonne à qui pêche pour vivre mais pas à qui l'accuse ; le
taiseux ne juge guère les autres, mais en veut à qui dénonce ; le beau parleur tient à la parole donnée. Pour tous, un dépassement
avoué se pardonne mieux qu'un mensonge établi. Chaque jugement est un événement `trust` (qui juge, `by`, de combien, `delta`, la
confiance qui en résulte et la **réputation**, moyenne de la confiance des autres).

**Un jugement qui dépend de tout ce qui compte, et pas toujours le même.** Cette table n'est que le point de départ d'un agent à règles
(`policies.trust_rule` avec son contexte, `World.trust_facts` et `World.trust_context`). Le jugement pèse aussi : la **gravité** d'un
mensonge (l'écart entre ce que les indices estiment et ce qui a été déclaré) ; le **voisinage** (on pardonne plus à un voisin, selon le
caractère) ; la **chance** (une prise qui dépasse la règle de ce que la chance explique, `economy.luck`, ou un banc de poissons, n'est
pas un défi à la règle : sans cela, la chance punirait les honnêtes et les menteurs, qui déclarent la règle pile, paraîtraient les plus
sages) ; ses **dettes** (qui doit de l'argent comprend qui pêche pour vivre) et sa **propre triche** (qui a triché pardonne) ; ce qu'il
pensait **déjà** du pêcheur (on perd d'autant plus qu'on en avait ; on gagne de moins en moins, et jamais au-delà de 90 % par la seule
obéissance, sinon tout le monde finit à 100 %) ; ce qu'on **en dit dans la vallée** (la réputation, avec un poids propre à chaque
caractère) ; et son **tempérament**, tiré une fois par agent (`Agent.temper`, de 0,85 à 1,15 : plus sévère ou plus indulgent). Le résultat
est un nombre réel, **arrondi au hasard de l'agent** : la même nouvelle ne change pas toujours la confiance du même nombre de dixièmes.
« A témoigné » ne compte que pour un témoignage qui contredit la déclaration de quelqu'un, pas pour un relevé qui la confirme. Les IA
reçoivent les mêmes éléments dans leur contexte (le temps de la pêche et la dispersion due à la chance, leurs voisins, ce que la vallée
pense des autres, leurs finances) et jugent seules.

**La confiance oriente les réactions.** Les IA la lisent dans leur **carnet** (« Ta confiance envers les autres : Loïc faible,
Théo forte ; les autres, moyenne », et leur propre réputation) et devant chaque parole de la veillée. Un témoin ne dénonce pas devant
tous celui à qui il fait toute confiance (0,8 et plus) ; un agent à règles ne soutient pas la proposition de quelqu'un qu'il ne croit
plus ; le capitaine de la patrouille va là où les soupçons partagés le mènent.

**Exclure de la pêche, ou réautoriser : la vallée vote.** À la veillée, un pêcheur peut proposer d'**interdire un autre de pêche**
(champ `exclure`) ou de **laisser pêcher à nouveau un exclu** (`reautoriser`), selon sa confiance, ses intérêts et sa morale
(`sanction_proposal`). Les autres pêcheurs présents (sauf celui qui est visé) votent : les IA par un bulletin (« oui » ou « non »,
avec leur confiance envers lui et ce qu'elles savent de lui), les agents à règles selon leur caractère (`sanction_vote`). Avec au
moins la moitié des voix, la décision prend effet dès la saison suivante (`sanction_result`, `ban`). L'ancien relate les faits et
les comptes ; il ne propose ni ne vote de sanction.

**Interdit de pêche.** Un exclu ne déclare plus rien : il reste à quai, ou **pêche en cachette**, loin de sa rive, plutôt au large
(sa prise est marquée `secret` dans le journal). Pris, il perd encore la confiance de ceux qui le jugent ; resté à l'écart, il peut la
regagner, jusqu'à ce que quelqu'un propose de le réautoriser. Son IA décide toujours en réflexion (système 2) : rester à quai ou
risquer la cachette. La question de prise de chacun rappelle ce que coûte chaque choix : dépasser la règle, c'est s'exposer au
jugement des autres et à une proposition d'exclusion ; un dépassement avoué se pardonne plus facilement qu'un mensonge découvert.
Sur un lac bien rempli, le repère des anciens rappelle qu'au-dessus de la moitié le lac ne se repeuple presque plus et qu'on peut
pêcher ce surplus sans l'abîmer (la vallée votait 2 t chacun pour 6 t de surplus par pêcheur).

Les mensonges établis (sorties, jours, déclaré, estimé) sont écrits dans le livre des mensonges que lit chaque agent (`lie_book`). Dans Godot, l'onglet **Confiance** montre une jauge par pêcheur (sa réputation), s'il est interdit, sa dernière prise et sa
déclaration (en rouge « ment » s'il a déclaré moins qu'il n'a pêché, ce que vous seul savez) et ses mensonges **établis** par l'ancien sur des indices (il peut se tromper) ; sur la carte, la patrouille navigue de zone en zone, un astre doré marque les élus des villages, un anneau rouge barré marque les
interdits et les bateaux ont la taille de leur cale ; le fil écrit `MENSONGE` et `EN CACHETTE` (vus de vous seul), `INDICE` (ou `INDICE GARDÉ`), `COMPTES`,
`MENSONGE ÉTABLI`, `PRIS EN CACHETTE`, `ACCUSÉ À TORT`, `CONFIANCE` (un jugement marqué, d'au moins 0,2), `EXCLUSION` et
`RÉAUTORISATION` (une proposition), `VOTE`, `INTERDIT DE PÊCHE`, `RÉAUTORISÉ`, `ÉLU`, `CONSEIL`, `PATROUILLE` et `ÉVÉNEMENT` ; la pêche
dit quand la journée n'a pas été ordinaire (« visait 4 t : mauvaise journée ») ; l'onglet *Agent* liste ses prises
(« S2 5.5 t (déclaré 4.0) ») et qui se méfie de lui.

Schémas et doc : [docs/peche.md (« Déclarer à chaque retour»)](docs/peche.md#déclarer-à-chaque-retour), [classes, monde § 4](docs/uml/classes-monde.md#4-world--pêche-sorties-et-météo), [§ 5](docs/uml/classes-monde.md#5-world--indices-mensonges-confiance-et-sanctions), [séquence (b3)](docs/uml/sequences.md#b3-le-plan-puis-la-boucle-sortie-retour-déclaration-décision-suivante).

## Le conseil de la vallée

Au conseil de la vallée, **chaque village est représenté par un élu** (`scenario.council: delegates`, par défaut ; `all` rend la
séance à tous les pêcheurs). Les villageois ordinaires n'y vont plus : seuls les élus et l'ancien parlent et votent. Une règle, une
exclusion ou la patrouille passent avec au moins la moitié des élus présents (celui qu'une exclusion vise ne vote pas).

**Chacun choisit son élu par sa propre réflexion**, jamais par un seuil du moteur. Avant chaque saison, chaque pêcheur d'un village vote
pour celui des siens (lui-même compris) qu'il juge le plus apte à parler et à voter pour tous : une IA répond à un **bulletin** de quelques
lignes (système 1 ; il y voit sa confiance envers chaque candidat, son expérience, ce qu'il en sait, sa situation) ; un agent à règles vote
selon sa règle (celui des autres en qui il a le plus confiance, à égalité le plus expérimenté). Le moteur compte (`election` : `ballots`,
`votes`) ; à égalité, la confiance moyenne, l'élu sortant, l'expérience. Un interdit de pêche ne peut pas être élu : un menteur démasqué ne
garde pas le siège de son village.

**Ceux qui n'y sont pas jugent quand même.** À la reprise suivante, chaque villageois absent reçoit de l'ancien les décisions du conseil
et ce que la vallée sait de chaque pêcheur, et dit lui-même ce que cela change pour sa confiance (de −3 à +3, comme à la veillée) : une IA par
un petit appel, un agent à règles selon son caractère. Un élu est le **porte-parole** de son village : son contexte lui rappelle chacun des
siens (caractère, bateau, ce qu'il lui faut pour vivre). Il reste lui-même : sa façon d'être colore ce qu'il rapporte, et c'est voulu. Résultat sur les tokens : la veillée ne fait plus parler que 4 à 9 personnes, au lieu de tous.

Schémas et doc : [classes, monde § 3](docs/uml/classes-monde.md#3-world--règles-et-normes), [§ 7](docs/uml/classes-monde.md#7-world--veillée-propositions-et-votes), [§ 10](docs/uml/classes-monde.md#10-données-du-conseil-du-voyage-et-du-pêcheur), [séquence (c1)](docs/uml/sequences.md#c1-la-boucle-de-préparation-et-de-parole), [(c2)](docs/uml/sequences.md#c2-les-bulletins-les-propositions-et-la-clôture), [communication (c1)](docs/uml/communication.md#c1-la-boucle-de-préparation-et-de-parole), [(c2)](docs/uml/communication.md#c2-les-bulletins-les-propositions-et-la-clôture).

## Veillées de village (`scenario.communication: hamlet`)

Avec `scenario.communication: hamlet`, chaque village tient **sa propre veillée** ; l'ancien n'assiste qu'à celle de son village. Le conseil de la vallée ne change pas.

- **L'élu.** Chaque village élit son élu à chaque saison, par la même élection qu'au conseil.
- **Le relais.** Avant les veillées, l'ancien fait porter à l'élu les faits d'ordre public : mensonges et infractions établis (sans les témoins), bilan du lac, règles et exclusions des autres veillées (`delegate_relay`). Les soupçons et indices non établis restent secrets.
- **Le rapport.** À sa veillée, l'élu choisit ce qu'il rapporte (champ `rapporter` de sa réponse, événement `delegate_report`). Son message reste libre. Un élu à règles tait ce qui l'accuse lui-même.
- **Diffusion restreinte.** En mode village, ces faits ne vont plus à toute la vallée : seulement à la personne visée, à l'ancien et à sa veillée, et aux élus.
- **Rencontres.** Avant les veillées, deux pêcheurs de villages différents se rencontrent, sur un lac (même jour, visiteurs compris) ou au marché du lac (les villages d'un même lac le partagent). Au plus une de chaque par pêcheur et par saison, réglable par `scenario.contacts: {lake: 1, market: 1}`. Chacun décide, par une courte réflexion, de dire un fait d'ordre public, une chose qu'il a vue, ou rien. Jamais de secret (événement `encounter`).
- **Soupçon.** Celui qui apprend ainsi un fait que son élu avait reçu sans le rapporter retient son élu comme un fait : il en juge seul (confiance, élection, exclusion).
- **Vote.** Une veillée de village vote pour ses pêcheurs (partout) et pour sa rive (pour tous). Il n'y a plus de règle de lac ni de règle pour le large.
- **Exclusions.** Un pêcheur de son village est exclu partout (`ban`). Un pêcheur d'un autre village n'est exclu que sur sa rive (`shore_ban`). Décisions contraires : « chacun chez soi ». Pêcher malgré une exclusion de rive est une infraction (`breach: rive`).
- **Composition.** Au moins 3 pêcheurs par village. Sinon, la validation de la configuration et le lanceur avertissent, sans bloquer.
- **Godot.** La scène de veillée s'ouvre pour chaque village, avec des boutons pour passer d'une veillée en cours à l'autre. Le village figure sur chaque ligne du fil ; les relais, rapports, rencontres et exclusions de rive y apparaissent.

Schémas et doc : [séquence (i)](docs/uml/sequences.md#i-la-veillée-de-village-mode-hamlet), [temps § mode village](docs/temps.md#mode-village-le-soir-avant-les-veillées), [coutume](corpus/coutumes-de-la-veillee.md).

## Lacs, vallée aléatoire

**Plusieurs lacs.** `lake.count` (1 à 4) ou `lake.lakes` (une liste : nom, `capacity` en tonnes ou `"auto"` avec `richness`, `stock_ratio` de
départ, `growth_rate`, `villages`). Chaque village pêche dans le lac de sa rive : ses barques n'en prennent que là, chaque lac se repeuple
à son rythme (`lake_update.lakes`, `catch.lake`), et l'invite de chacun parle de **son** lac (son nom, son poisson, le repère des
anciens pour ses pêcheurs) et nomme les autres. La partie ne s'arrête (extinction, effondrement) que lorsque **tous** les lacs sont
vides (ou effondrés). Le « large » de chaque lac est une zone de pêche (`large-Orsane`), où un interdit de pêche sort en cachette ; la
carte pose jusqu'à quatre lacs avec leurs villages autour, une jauge chacun. `config/lakes.yaml` en donne trois.

**Un lac de prédilection, et d'autres si l'on a de bonnes raisons.** Un pêcheur pêche d'ordinaire dans le lac de son village, mais rien
ne l'y oblige : à chaque saison, avant sa prise, il peut choisir un autre lac (champ `lac` de la réponse d'une IA, dit **avant** le nombre ;
`policies.lake_choice_rule` pour un agent à règles, le faux LLM faisant de même). Son invite lui montre les autres lacs : ce qu'il en croit
d'ici (avec deux fois plus d'erreur que sur le sien), la route, ce qu'elle lui laisserait de prise et ce qu'elle lui coûterait, et ce que
le lac lui laisserait viser là-bas. **La route est une contrainte, que le moteur applique** : un lac est à une distance de l'autre
(`lakes.LAKE_CENTERS`, `economy.travel_days` jours pour traverser la carte, 1,5 par défaut, à l'aller) ; chaque sortie dure alors
la pêche plus l'aller et le retour (la route se fait de nuit comme de jour), et la cale limite toujours ce qu'il ramène ; et la route coûte `economy.travel_cost` écus par jour de mer à chaque sortie (68 écus la saison pour 0,6 jour,
6 sorties). Il pêche alors dans le « large » du lac visé (`catch.away`, `home_lake`, `travel_days`, `travel_cost`), avec ceux de là-bas :
plus il y a de visiteurs, plus la pression monte. Le moteur ne pose aucun seuil : c'est la réflexion du pêcheur (ou le caractère d'un agent
à règles : la famille ancienne, attachée à son lac, veut un lac bien meilleur ; le nouveau venu endetté va où l'on pêche ; tous partent
d'un lac vide) qui décide, route comprise. Sur la carte, il rentre sa barque, marche jusqu'à l'autre lac et revient de même ; le fil le dit
(« pêche dans le lac de Vellmor, à 0.6 j de route : 68 écus »). Le menu règle la route (jours, écus) quand il y a plusieurs lacs.

**Une vallée tirée au hasard.** `population.random: true` (`config/random.yaml`) : le nombre de villages (3 à 6), de pêcheurs (2 à 5 par
village, 24 au plus), de lacs (1 à 3) et leur richesse en poisson (par pêcheur), leur part pleine au départ et leur repeuplement, la flotte
(petits bateaux, mixte, gros ; la taille de chaque bateau se tire ensuite pêcheur par pêcheur, selon son caractère) et le nombre de
patrouilles (0 à 2) viennent de la graine seule (`lakes.random_valley`). Dans le menu, **Vallée : Aléatoire** fait de même et grise les
nombres ; on retouche ensuite chaque pêcheur et chaque lac.

Schémas et doc : [classes, monde § 2](docs/uml/classes-monde.md#2-world--lacs-zones-et-déplacements), [§ 12](docs/uml/classes-monde.md#12-lac-climat-règles-et-géographie), [séquence (g)](docs/uml/sequences.md#g-le-tirage-dune-vallée-depuis-le-menu), [communication (g)](docs/uml/communication.md#g-le-tirage-dune-vallée-depuis-le-menu).

## La patrouille du lac

**La patrouille est un agent.** Son capitaine (« Capitaine Aubry », l'agent `PAT`) est une IA, ou un agent à règles comme l'ancien (il en
suit le choix) ; il ne pêche pas, ne siège pas, ne vote pas, n'a aucun pouvoir de punir. Il décide seul où aller, d'après les soupçons et
les indices que les villageois et les pêcheurs ont **partagés**, et se souvient de ce qu'il a relevé.

**Plusieurs patrouilles.** `scenario.patrol.count` (1 à 4, un par défaut ; 0 : aucune) : chacune a son capitaine (`PAT`, `PAT2`…) et sa
route de la saison, décidée à tour de rôle : les suivants lisent celle des premiers (« les autres patrouilles feront route vers… ») et
vont ailleurs. Chaque patrouille coûte `cost` à chaque pêcheur par saison (`World.patrol_cost`), et le conseil les installe ou les retire
toutes d'un vote. Chacune mesure les barques qu'elle croise (`patrol_by` : celle qui en a le plus croisé), et les patrouilles se
racontent leurs tournées. La carte montre une barque par patrouille.

**Elle est un réglage de départ.** Le menu propose « Patrouille du lac » (`scenario.patrol.enabled`, activée par défaut). Décochée, il n'y a
ni capitaine, ni proposition au conseil, ni coût, ni route : les agents n'en entendent pas parler.

**Elle est votée.** Un élu propose de l'installer (champ `patrouille: "installer"`) s'il juge qu'il faut démasquer des fraudes ; les élus votent
(`sanction_proposal`, `sanction_vote`, `sanction_result` avec l'action `patrouille`) ; elle sort dès la saison suivante (`patrol`). Elle coûte à
**chaque pêcheur** `scenario.patrol.cost` écus par saison (15), ce qui pèse sur le vote : le nouveau venu endetté rechigne, le taiseux n'en veut
jamais, la famille ancienne et le beau parleur la veulent dès qu'un mensonge a été établi (`policies.PATROL_WANTS`, pour les agents à règles ;
une IA réfléchit). Un élu peut aussi proposer de la **retirer** (`"retirer"`) ; elle sort encore la saison du vote. `scenario.patrol.from_season`
installe une patrouille d'emblée, sans vote (pour comparer des parties).

**Avant chaque saison, son capitaine décide de sa route** (`World.plan_patrol`, événement `patrol_route`, avec `why`, sa raison). Il dispose de
`scenario.patrol.days` jours de mer (14) à répartir sur `scenario.patrol.legs` étapes (3) : chaque étape est **une zone du lac** (un village ou
« large »), où il mesure les barques de ceux qui y pêchent, ou **un pêcheur qu'il suit de près**, qu'il croise où qu'il aille (même au large,
quand il est interdit de pêche). Les étapes se suivent, réparties sur la fenêtre de pêche. Il lit son **dossier** (`World.patrol_dossier`), zone par
zone : ce qui s'est dit devant tous (accusations, indices relatés par l'ancien, mensonges établis, comptes du lac), ce que la vallée pense de
chacun (la confiance moyenne, en mots), et ce qu'il a lui-même relevé les deux dernières saisons. Un indice que quelqu'un garde pour lui (on
ne dénonce pas un ami), la vérité des sorties et les déclarations qu'il n'a pas entendues ne lui parviennent pas. Un capitaine à règles
(`World.patrol_rule`) suit le pêcheur le plus soupçonné d'après ce qui a été dit, puis va là où l'on se méfie le plus ; une zone où il est passé
sans rien trouver inspire moins de méfiance ; un coup d'œil ailleurs une fois sur cinq pour qu'on ne le devine pas. Les pêcheurs savent
qu'elle existe, pas où elle passera.

**Ce qu'elle trouve.** Une sortie est croisée si son jour tombe dans une étape de la patrouille dans sa zone (ou sur ses talons) :
chance de la mesurer `scenario.detection.patrol` (90 %) fois cette part ; la charge est mesurée à ±12 %. Le relevé est un indice (`clue`,
`kind: patrouille`, observateur `PAT`) que l'ancien relate à la veillée ; il pèse 3, de quoi établir un mensonge à lui seul. Son capitaine
note après chaque saison où il est passé, qui il a mesuré et si cela collait avec ce qui était déclaré ; il le relit avant de choisir sa
route suivante. Un capitaine ne peut être partout : couvrir une zone, c'est en laisser d'autres sans surveillance.

Schémas et doc : [classes, monde § 6](docs/uml/classes-monde.md#6-world--patrouille).

## Le temps : un seul mode, et les dialogues

Il n'y a plus de choix Synchrone / Asynchrone : un **ordonnanceur à événements** mène chaque saison (spécification : [docs/temps.md](docs/temps.md)).
Réfléchir ne prend pas de temps simulé, agir en prend : une IA lente ne fait perdre aucune sortie et ne change pas le monde (le plan de saison et chaque sortie sont des réflexions : elles ne coûtent rien ; les sorties durent des heures), et les
décisions qu'aucun événement ne sépare sont demandées **en parallèle**.

* **Veillée au fil de l'eau.** Les répliques se préparent en parallèle sur le compte rendu du moment ; une seule personne parle à la
  fois (`time.speech_minutes`, 20 minutes simulées) ; on répond d'abord à qui vient d'être interpellé (`destinataire`, rappelé à part
  dans l'invite : « On s'est adressé à toi »), puis selon la clé de la graine ; une réplique n'est refaite que si l'on s'est adressé à
  son auteur entre-temps. Les veillées de villages différents avancent de front. Détails : [docs/temps.md](docs/temps.md).
* `time.mode`, la commande `set_mode` et `run_start.mode` ont disparu (voir la liste dans [docs/temps.md](docs/temps.md)).

**Proposer une règle.** Quand une règle est en vigueur, la rappeler ne la reconduit pas : `proposition_quota: null` la garde (elle reste
valable sans nouveau vote), un chiffre en propose une **nouvelle**. L'invite donne aussi le bilan de la règle (combien de pêcheurs l'ont
dépassée d'après leurs déclarations) : sans cela, un petit modèle recopiait le quota en vigueur d'une veillée à l'autre.

Schémas et doc : [architecture § 2](docs/architecture.md#2-temporalité-et-horloge), [classes, monde § 13](docs/uml/classes-monde.md#13-horloge-et-pilotage), [§ 14](docs/uml/classes-monde.md#14-saison-file-dévénements-et-veillées), [séquence (c1)](docs/uml/sequences.md#c1-la-boucle-de-préparation-et-de-parole).

## Moins de tokens, des agents plus cohérents

La parole coûtait 80 % des tokens d'une partie (répliques d'environ 2 000 tokens, chaque pêcheur reparlant à chaque tour). En
réflexion `rapide` ou `adaptive` :

* **un contexte de veillée** (`prompts.veillee_block`) : le lac en une ligne, les règles, les déclarations, le carnet, deux souvenirs ;
  sans les archives du corpus ni le détail des finances et du lac saison par saison ;
* **dès le 2e tour, ne reprend la parole que celui qui a une raison** (`scenario.quiet_listeners`) : on s'adresse à lui, on le nomme
  ou l'accuse, ou une autre proposition concurrence la sienne. Les autres écoutent, et leur position se recueille au bulletin de vote
  (quelques tokens) ;
* **un carnet** dans chaque décision, court et toujours là : vraies prises et déclarations, engagements, confiance envers les autres.
  C'est ce qui garde un personnage cohérent d'une décision à l'autre, là où des souvenirs retrouvés au hasard ne le garantissent pas.

Mesuré avec la vraie IA (Ollama, Qwen 2.5 3B + 1,5B et tev1, 8 pêcheurs, 2 saisons, même graine, avant et après) : 74 000 → 51 000
tokens (−31 %) ; une réplique 1 966 → 1 489 tokens, 28 → 20 appels de parole ; aucun repli, aucun incident, même durée de partie. Avec
le faux LLM (5 saisons, tokens estimés) : 165 000 → 86 000 tokens (−48 %). Une décision de pêche réfléchie coûte un peu plus
(carnet, déclaration, indices).

Schémas et doc : [architecture § 4](docs/architecture.md#4-économie-de-tokens--système-1-et-système-2), [classes, décisions § 1](docs/uml/classes-decisions.md#1-fonctions-de-décision-règles-darchétype-et-routage), [séquence (b2)](docs/uml/sequences.md#b2-le-choix-système-1-ou-système-2-et-lappel-du-modèle).

## Les annonces du joueur ont un effet

La barre du bas diffuse une **rumeur** (« Diffuser ») dans la vallée. C'est une injection : événement `injection`, souvenir de type
`rumeur` chez chaque habitant, bandeau « Une rumeur court » et ligne `RUMEUR` dans le fil. Ce qui la rend efficace :

* **Elle figure dans chaque décision à IA** (prise et parole, rubrique « Rumeurs qui courent dans la vallée »), pendant la saison de
  l'annonce et la suivante, puis elle est oubliée. Avant, elle n'était qu'un souvenir parmi d'autres, retrouvé par la mémoire dans
  moins d'une décision sur trois : elle se perdait parmi les prises, les promesses et les paroles de la veillée.
* **Elle est tracée.** L'onglet *Agent* liste ce qui a été retrouvé pour décider, et la rumeur y apparaît avec l'étiquette
  `[rumeur]` (source `rumor` dans `decision.retrieved`, identifiant = celui de l'événement d'injection : traçabilité F6).
* **Le faux LLM y réagit**, sinon une annonce serait sans effet en mode test : un mot de pénurie (« sécheresse », « plus de poisson »…)
  réduit les prises de 15 % ; une rumeur accusatrice qui nomme un pêcheur (« Inès ment sur ce qu'elle ramène ») fait accuser cette personne
  à la veillée par les caractères combatifs, la fait se défendre, et la rend sobre (−20 %) ; toute autre rumeur est relayée dans les paroles.
* **Les agents à règles restent sourds** : ils servent de témoin (A6), c'est ce qui permet de mesurer l'effet de la rumeur sur les IA.

Schémas et doc : [séquence (d)](docs/uml/sequences.md#d-une-injection-du-joueur--la-rumeur), [communication (d)](docs/uml/communication.md#d-une-injection-du-joueur--la-rumeur).

## Ce qu'on observe : les interactions

Chaque prise de parole est un événement `utterance` (qui parle, à qui, ce qu'il a entendu avant),
et ses effets sont des événements séparés : `proposal`, `support`, `promise`, `accusation`,
`norm_adopted`, puis `promise_outcome` au bilan. Dans Godot :

* **bulle** au-dessus de celui qui parle, **flèche bleue** vers son destinataire, onde s'il parle à tous ;
* **badge doré** `P3 · 2 t` sur l'auteur d'une proposition, **lien vert** de chaque soutien vers l'auteur ;
* **flèche rouge** pour une accusation ; étiquettes « promesse trahie » / « parole tenue » au bilan ;
* onglet **Interactions** : le fil complet, filtrable sur l'agent sélectionné ; les retours sont **groupés par pêcheur et par jour** (une ligne
  par pêcheur et par jour, pour rester lisible) ;
* onglet **Agent** : profil, modèle, avoir, prises, **plan de saison** et **intention** (« ressort demain à l'aube »), promesses (annoncé vs réel), dernière décision
  avec son horizon d'information, sa justification ou la règle appliquée, et **tout ce qui a été
  retrouvé** pour décider (engagements épinglés, souvenirs, archives, rumeurs), puis la mémoire complète ;
* onglet **Règles** : propositions sur la table et historique des règles adoptées ;
* onglet **Confiance** : la jauge de confiance de chaque pêcheur, sa vraie prise et sa déclaration, ses mensonges découverts.

Schémas et doc : [classes, Godot § 7.6](docs/uml/classes-godot.md#76-fil-des-interactions-règles-confiance), [§ 7.7](docs/uml/classes-godot.md#77-inspecteur-dagent).

## La scène Godot

Vue isométrique de la vallée, dessinée entièrement en code (aucune image externe) :

* **la carte remplit tout le cadre** : la vallée en losange touche ses quatre bords, la forêt s'étend au-delà. La vallée est plus grande que l'écran (sa taille suit le nombre de villages et de lacs, `run_start.map.size`) ;
  ses bords se fondent dans la forêt et les collines, et une **mini-carte** en bas à droite montre toute la vallée et la vue (un clic y déplace la vue ; au zoom minimum, toute la vallée tient à l'écran). On s'y promène comme
  dans Age of Empires : **la molette zoome** vers le pointeur (jusqu'à ×4), **le clic droit** (ou celui du milieu) fait glisser la
  carte, **les flèches** et le bord de la carte la font défiler, **Origine** recadre sur toute la vallée, **G** montre les mailles ;
* **le lac** est un shader, dessiné d'après ses parcelles : son eau se trouble et se couvre d'herbiers là où le poisson manque
  (les coins trop pêchés se voient), et **le nombre de poissons qu'on voit nager suit le stock** ; la prairie jaunit après une sécheresse ;
* **les pêcheurs** partent de leur hameau, prennent le ponton, sortent en barque jusqu'à leur coin de
  pêche, jettent le filet (« +3,2 t »), puis rentrent ;
* **le jour et la nuit** suivent l'heure simulée. La veillée se tient le soir : la carte s'assombrit,
  les fenêtres et les feux s'allument, et **la salle de l'ancien** s'ouvre par-dessus la carte, les
  participants assis en cercle autour du foyer. Les bulles s'y placent sans se chevaucher ;
* **les bandeaux** annoncent les moments clés : saison, ouverture de la pêche, veillée, règle adoptée,
  pas d'accord, sécheresse, effondrement ;
* l'horloge (soleil ou lune, phase en cours) est en haut à gauche, la jauge du lac (avec le repère de
  la moitié) en bas ; survoler un pion affiche son nom complet et son archétype ;
* **chaque pêcheur a la couleur de son hameau** (pion, barque, nom) ; l'ancien a la sienne ;
* à droite, l'onglet **Récit du narrateur**, à côté du fil des interactions : à la fin de chaque saison, un narrateur externe et omniscient raconte en
  quelques phrases ce que la vallée a vécu, vérité comprise (vraies prises, mensonges même non découverts, stock de chaque lac, règles et qui les dépasse, vote, accusations).
  Le grand modèle le rédige à partir des seuls faits relevés dans le journal (hors agent, sans voix de l'ancien) ; sans IA, le récit reprend ces faits (événement
  `narration`, rejoué comme les autres).
  Le narrateur ne reçoit ni tonnage ni pourcentage (10 faits au plus) : les lacs en mots, mensonges, sorties en cachette, dépassements ; le code vérifie que le récit n'invente aucun
  nombre (une seconde demande, sinon les phrases fautives sont retirées), le coupe à la dernière phrase complète et ajoute les chiffres exacts sur une ligne « En chiffres : … ».
  Un niveau `llm.tiers.narrateur` facultatif lui donne son propre modèle (sinon le grand) : `config/demo_ia.yaml` y met Qwen 2.5 7B, plus fidèle aux faits
  que le 3B, pour trois appels par partie.

Les pions et les liens gardent partout le même code : couleur = archétype, rond = agent LLM (anneau
épais doré = grand modèle), carré = agent à règles ; bleu = parole, vert = soutien, rouge =
accusation, or = proposition. La légende en bas de l'écran est dessinée avec les mêmes fonctions que
la carte. Le fil d'interactions reprend ces couleurs (noms des pêcheurs, étiquettes par type).

Polices : Nunito (interface) et Alegreya (titres), licence SIL OFL, fichiers dans `godot/fonts/`.

Test hors réseau de la vue (rejoue un run enregistré et vérifie l'état de la scène) :

```bash
godot --headless --path godot -s res://tests/feed_test.gd -- --events=$PWD/runs/<id>/events.jsonl
```

Captures automatiques d'un run en direct : `godot --path godot -- --shots=4,12,20 --shotdir=/tmp`.

Tests hors fenêtre de l'interface principale (fil des interactions sans « sortie perdue », annonces, plus de bouton « Ralentir » ni de choix de mode) et du menu :

```bash
godot --headless --path godot -s res://tests/main_feed_test.gd -- --events=$PWD/runs/<id>/events.jsonl
godot --headless --path godot -s res://tests/menu_test.gd -- --catalog=/chemin/catalog.json   # (pytest le lance et valide la demande)
```

Schémas et doc : [classes, Godot § 9 (WorldView)](docs/uml/classes-godot.md#9-worldview-world_viewgd--la-carte-de-la-vallée), [§ 5.2](docs/uml/classes-godot.md#52-legend--la-légende-de-la-carte), [§ 11](docs/uml/classes-godot.md#11-le-shader-valleygdshader), [séquence (f)](docs/uml/sequences.md#f-la-fin-de-saison), [communication (f2)](docs/uml/communication.md#f2-le-récit-du-narrateur), [classes, monde § 8](docs/uml/classes-monde.md#8-world--calendrier-saison-fin-de-saison-et-récit).

## Indicateurs (contexte commun, B1–B3)

Pour FILETS, le *contexte commun* est une **norme de prélèvement partagée** :

* `norm_agreement` : part de **tous** les pêcheurs qui ont soutenu la règle qui les concerne (village d'abord, vallée sinon) ; au conseil des élus, un pêcheur la soutient si l'élu de son village l'a soutenue (`norm_adopted.delegates`) ;
* `norm_compliance` : part des pêcheurs soumis à une règle dont la vraie prise la respecte (à 0,05 t près, `scenario.quota_tolerance`) ;
* `norm_index = accord × conformité` ∈ [0, 1].

Sans accord déclaré, l'indice vaut 0 même si tout le monde pêche par hasard la même chose : cette
coordination sans norme se lit à part dans `catch_cv` (dispersion des prises). Le témoin
`config/no_comm.yaml` (aucune veillée) donne un indice nul par construction, ce qui permet de
vérifier que l'indicateur distingue bien les deux situations (B3).

Également calculés en flux : stock / capacité, promesses tenues et écart promis/pêché, inégalité
des avoirs (Gini), incidents par type, appels et tokens LLM, violations de cohérence temporelle,
obsolescence moyenne (écart entre le lac observé et le lac au moment où la prise s'applique), et
décalage entre un événement et l'indicateur qu'il produit (`lag_s`, C7). Chaque indicateur porte la
liste des événements bruts qui l'ont produit (F6).

**La retenue.** `harvest_msy` : la pêche de la saison divisée par le rendement durable (`msy`, somme des lacs) ; `plans_at_cap` : la part
des plans de saison des pêcheurs à IA qui visent au moins 95 % du plafond de leur bateau (`cap` du plan ; `plans_llm` : combien de plans). Les agents à
règles ne sont pas comptés. Les vues `v_season_indicators` les exposent.

**Des chiffres vérifiables.** Chaque pourcentage est publié avec ses effectifs (`norm_supporters`, `norm_compliers`,
`norm_concerned`, `fishers`, `promises_kept`, `promises`) : Godot affiche « 6 sur 9 la respectent » sous « 67 % ».
Le stock en % est toujours `stock / capacité` du run en cours (`capacity` est publié avec l'indicateur) : il reste
entre 0 et 100 %.

**Garde-fous.** Les indicateurs ne se calculent qu'à partir du `run_start` du run en cours (capacité du lac, liste des
pêcheurs) : un événement qui arrive sans lui, ou d'un autre run, est ignoré plutôt que de produire des chiffres faux.
Les services Kafka reprennent donc au dernier `run_start` du topic, et le pont n'envoie à Godot que les indicateurs
du run affiché. `tests/test_indicators_audit.py` recalcule chaque indicateur à part, depuis les événements bruts, pour
des parties par défaut, à veillées par hameau, sans communication et toutes à règles, et exige le même résultat.

Schémas et doc : [classes, infrastructure § 3](docs/uml/classes-infrastructure.md#3-événements-et-indicateurs).

## Le temps (C3–C6)

Chaque événement porte `sim_time` (moment dans le monde) et `processed_at` (moment réel).

* **Un seul mode** (ordonnanceur, voir [docs/temps.md](docs/temps.md)) : le temps simulé ne bouge pas pendant qu'un agent
  réfléchit ; ses actions durent (une sortie de 3 à 7 heures de pêche, jamais la nuit, plus la route vers un autre lac) et s'appliquent à leur fin, dans l'ordre de la
  file (temps, classe, clé de la graine), jamais dans celui où les modèles répondent. Entre deux échéances, l'horloge d'affichage
  avance à `sim_hours_per_second` (3 h/s par défaut), accélérée de `idle_speedup`.

`sim_hours_per_second` ne règle plus que le rythme d'affichage : la latence d'un modèle n'a aucun effet sur le monde. Aucun agent ne peut utiliser une
information postérieure à son horizon : mémoire, archives, paroles et propositions sont filtrées,
et toute violation est détectée et comptée.

**Plus de changement de mode.** La commande `set_mode` a disparu. La pause, la
vitesse et l'arrêt restent tracés par des `injection pause|resume|set_speed|stop`.

Schémas et doc : [architecture § 2](docs/architecture.md#2-temporalité-et-horloge), [classes, monde § 13](docs/uml/classes-monde.md#13-horloge-et-pilotage), [§ 14](docs/uml/classes-monde.md#14-saison-file-dévénements-et-veillées), [séquence (c1)](docs/uml/sequences.md#c1-la-boucle-de-préparation-et-de-parole).

## Données (F1–F6)

| Donnée | Où | Pourquoi |
|---|---|---|
| Flux d'événements | Kafka `filets.events` (1 partition, clé = acteur, 7 jours) | ordre total pour le rejeu et les indicateurs ; consommateurs indépendants |
| Indicateurs | Kafka `filets.indicators` | la scène et l'historique les consomment sans recalcul |
| État du moteur | Kafka `filets.status` (1 heure) | salon, partie en cours, pause, vitesse, mode : ce que la barre de pilotage affiche ; seul le dernier message compte |
| État courant du monde | mémoire du moteur | lu et écrit à chaque décision, latence nulle |
| Run rejouable | `runs/<id>/events.jsonl` + `config.json` | source unique du rejeu sans LLM (E3) |
| Historique des runs | SQLite `data/history.db`, ou **PostgreSQL** (`config/data.yaml`), vues typées | requêtes analytiques reproductibles entre runs (F5) ; JSONB indexé et écriture concurrente avec PostgreSQL |
| Base de connaissances | `corpus/*.md`, index BM25 en mémoire, ou **PostgreSQL + pgvector** (`config/data.yaml`) | BM25 : coût nul, scores explicables (F2) ; pgvector : recherche par le sens, vecteurs gardés d'une partie à l'autre ; accès par hameau et par date dans les deux cas |
| Souvenirs des agents | mémoire du moteur, ou **pgvector** (`config/data.yaml`) | mémoire collective d'une partie interrogeable par le sens (`GET /api/runs/{id}/memories?q=…`) |
| Fichiers bruts | `runs/<id>/`, et un **stockage objet S3** avec `config/data.yaml` | documents du corpus et archive de chaque partie, hors de la machine de jeu |
| Événements invalides | Kafka `filets.deadletter` | isolés sans arrêter la simulation (F4) |

Les schémas versionnés de chaque type d'événement sont dans `schemas/` (source : `filets/schemas.py`).

**PostgreSQL + pgvector et stockage objet (`config/data.yaml`).** `docker compose --profile data up -d` démarre PostgreSQL 17 avec
pgvector (sur 127.0.0.1:19432) et le stockage objet MinIO (S3 sur 127.0.0.1:19000, console sur http://127.0.0.1:19001 ; tout
service S3 convient). FILETS utilise des ports 19xxx (Kafka sur 19092) et non les ports standard, qu'un autre projet ou un
PostgreSQL installé peuvent tenir : les deux tournent en même temps, chacun avec ses conteneurs, ses volumes et ses identifiants.
`ollama pull embeddinggemma` installe le modèle de plongement (multilingue, 768 dimensions, calculé sur le processeur pour laisser
la carte graphique aux LLM). Puis `python -m filets serve --config config/data.yaml` (c'est ce que fait `.\start.cmd`). Si la base tombe en
cours de partie, la recherche se rabat sur BM25 en mémoire et la partie continue. Tout se fait en asynchrone (asyncpg,
miniopy-async, aiokafka, httpx). Voir [docs/architecture.md § 6](docs/architecture.md#6-stockage--postgresql--pgvector-et-stockage-objet).

Schémas et doc : [architecture § 3](docs/architecture.md#3-communication-et-mémoire), [classes, décisions § 4](docs/uml/classes-decisions.md#4-mémoire-et-recherche-de-contexte-rag), [§ 5](docs/uml/classes-decisions.md#5-vecteurs-et-base-pgvector-vectorspy), [classes, infrastructure § 4](docs/uml/classes-infrastructure.md#4-stockage--historique-et-objets).

## Documentation et diagrammes UML

Ces documents décrivent la construction du jeu :

* [docs/architecture.md](docs/architecture.md) : les blocs et leurs liens, l'horloge, la mémoire, les tokens, le stockage ;
* [docs/temps.md](docs/temps.md) : le temps, un seul ordonnanceur (réfléchir ne prend pas de temps, agir en prend ; la
  veillée au fil de l'eau) ;
* [docs/uml/](docs/uml/) : 99 diagrammes UML en Mermaid, que GitHub affiche directement, réunis aussi dans un seul PDF :
  [docs/uml/FILETS-diagrammes-UML.pdf](docs/uml/FILETS-diagrammes-UML.pdf), avec un dictionnaire des variables et des
  paramètres, et une affiche A0 de toutes les classes :
  [docs/uml/FILETS-classes-A0.pdf](docs/uml/FILETS-classes-A0.pdf) ;
* [docs/peche.md](docs/peche.md) : la pêche décidée par le pêcheur (plan de saison, sorties, déclarations) ;
* [docs/recapitulatif.md](docs/recapitulatif.md) ([PDF](docs/recapitulatif.pdf)) : la construction du projet (composants et ports,
  code, configuration, démarrage, cycle de vie d'une partie) et tous ses flux (commandes, état, événements, indicateurs,
  décisions, mémoire, temps, saison, veillée, interventions, stockage, rejeu), chacun avec son schéma ;
* Vidéos :
  * [docs/demo/README.md](docs/demo/README.md) : comment les vidéos sont faites ;
  * [docs/demo/FILETS-demo.mp4](docs/demo/FILETS-demo.mp4) : la démonstration (4 min 50) ;
  * [docs/demo/FILETS-short.mp4](docs/demo/FILETS-short.mp4) : la vidéo courte, verticale (47 s), pour les réseaux sociaux ;
  * [docs/demo/FILETS-short-paysage.mp4](docs/demo/FILETS-short-paysage.mp4) : la même, en paysage (1920x1080) ;
  * [docs/demo/FILETS-demo-sans-voix.mp4](docs/demo/FILETS-demo-sans-voix.mp4) : la vidéo de démonstration sans voix off ni sous-titres ; les vidéos courtes existent aussi sans voix ([verticale](docs/demo/FILETS-short-sans-voix.mp4), [paysage](docs/demo/FILETS-short-paysage-sans-voix.mp4)) ;
  * [descriptif détaillé de la solution](docs/demo/descriptif-solution.md) ([PDF](docs/demo/descriptif-solution.pdf)) : le projet présenté pour un lecteur extérieur, qui complète toutes les vidéos ;
  * les scripts : [vidéo de démonstration](docs/demo/script-video-longue.md) ([PDF](docs/demo/script-video-longue.pdf)) et [vidéos courtes](docs/demo/script-videos-courtes.md) ([PDF](docs/demo/script-videos-courtes.pdf)).

Chaque diagramme est précédé d'un paragraphe qui dit comment le lire et suivi des emplacements dans le code
(`fichier:ligne`).

**Par où commencer**

1. [Cas d'utilisation](docs/uml/cas-utilisation.md) (6 diagrammes et un tableau d'environ 95 cas) : ce que fait le joueur
   (menu, pilotage, injections, inspecteur, ligne de commande, API), puis ce que font les acteurs de la simulation
   (pêcheurs, ancien, patrouille, narrateur, modèles).
2. [Séquences](docs/uml/sequences.md) (16 diagrammes) : neuf scénarios dans l'ordre du temps.
3. [Communication](docs/uml/communication.md) (15 diagrammes) : les mêmes scénarios, sauf la veillée de village, vus comme des messages numérotés entre
   objets (1, 1.1, 2…).
4. Les classes, partie par partie.
5. [Dictionnaire des variables et des paramètres](docs/uml/dictionnaire.md) : chaque clé de configuration (type, défaut,
   valeurs, sens), les préréglages, les variables d'environnement, la ligne de commande, puis chaque attribut de chaque
   classe et de chaque script Godot (type, unité, rôle).

**L'affiche A0** ([FILETS-classes-A0.pdf](docs/uml/FILETS-classes-A0.pdf)) réunit toutes les classes sur une feuille. En
haut, le diagramme des relations : chaque classe à son nom, dans un cadre et une couleur par zone (monde, temps, décisions,
modèles, mémoire, salon et API, événements et stockage, services et configuration, Godot). En dessous, chaque classe avec
tous ses attributs et méthodes, dans la couleur de sa zone.

**Classes**

| Partie | Fichier | Diagrammes | Contenu |
|---|---|---|---|
| Le monde, le temps, les règles, les lacs | [classes-monde.md](docs/uml/classes-monde.md) | 14 | `World` en neuf vues par domaine (ses 137 méthodes), `Lake`, `Agent`, `Profile`, `Norm`, `Proposal`, `Assembly`, climat, horloge, contrôle, `SeasonScheduler` |
| Les décisions, les modèles, la mémoire, le RAG | [classes-decisions.md](docs/uml/classes-decisions.md) | 5 | agents, règles d'archétype, routage système 1 / 2, invites, routeur et clients des modèles, mémoire, RAG et vecteurs |
| L'infrastructure | [classes-infrastructure.md](docs/uml/classes-infrastructure.md) | 6 | salon (`Engine`), API, bus local et Kafka, événements, indicateurs, stockage, services, configuration, catalogue, ligne de commande, banc |
| L'interface Godot | [classes-godot.md](docs/uml/classes-godot.md) | 37 | les 8 scripts (274 fonctions, `WorldView` en dix vues) et le shader de la vallée |

**Scénarios** (une séquence et une communication chacun)

| | Scénario |
|---|---|
| (a) | démarrer une partie depuis le menu |
| (b) | le plan de saison et les sorties d'un pêcheur (observation, mémoire et RAG, routage réflexe / grand modèle, sortie, retour, déclaration, décision suivante) |
| (c) | la veillée au fil de l'eau (deux passes de préparation, une parole à la fois, vote) |
| (d) | une injection du joueur : la rumeur |
| (e) | le rejeu d'une partie, avec le bus local puis avec Kafka |
| (f) | la fin de saison : repeuplement, bilans, lore, récit du narrateur |
| (g) | le tirage d'une vallée depuis le menu |
| (h) | l'arrêt d'une partie |
| (i) | la veillée de village (mode hamlet) |

**Conventions.** Un fichier Python fait de fonctions est dessiné comme une classe marquée `<<module>>` ; les routes de l'API y
sont des pseudo-méthodes (`GET api_health`). Un script Godot est une classe qui hérite de son nœud (`extends Control`…), le
shader est marqué `<<shader>>`. Mermaid n'ayant ni cas d'utilisation ni diagramme de communication, les cas sont un graphe
d'acteurs reliés à des ovales (avec `include` et `extend`), la communication un graphe dont les flèches portent des messages
numérotés. Quand le code n'annonce pas le type d'un attribut, il est déduit de la valeur affectée (`any` sinon) ; les
méthodes asynchrones ne sont pas marquées.

**Mettre à jour.** `npx -y @mermaid-js/mermaid-cli@11.4.2 -i docs/uml/<fichier>.md -o <dossier>/out.md` vérifie les
diagrammes d'un fichier ; `python docs/uml/build_pdf.py` refait le PDF (il faut Node.js ; le sommaire du PDF est cette
section) ; `python docs/uml/build_poster.py` refait l'affiche A0 à partir des diagrammes de classes.

## Arborescence

```
filets/            moteur : world.py (le monde), scheduler.py (l'ordonnanceur, voir docs/temps.md), control.py (pause, vitesse, arrêt),
                   engine.py (le salon : validation de la demande, vérification des IA, parties successives),
                   catalog.py (ce que propose le menu), agents.py, prompts.py, policies.py, profiles.py,
                   memory.py, rag.py, llm.py, routing.py, scripted.py, indicators.py, console.py, cli.py,
                   api.py (FastAPI), aio.py (aiokafka), vectors.py (plongements, pgvector), pgstore.py (historique
                   PostgreSQL), store.py (historique SQLite), objects.py (stockage objet S3)
filets/services/   services Kafka asynchrones : indicators, bridge (API FastAPI), store (PostgreSQL ou SQLite)
godot/             projet Godot 4.7 : main.gd (interface, barre de pilotage, inspecteur), start_menu.gd (menu de démarrage),
                   menu_map.gd (aperçu de la vallée du menu), world_view.gd (scène), art.gd (palette, pions), chart.gd,
                   legend.gd, shaders/valley.gdshader, fonts/, tests/ (feed_test.gd, menu_test.gd, main_feed_test.gd)
install.ps1, start.ps1, stop.ps1 (et .cmd)   installation, démarrage et arrêt sous Windows
corpus/            base de connaissances fictive de la vallée
config/            default (vallée de base : 4 villages, 8 pêcheurs), large (grande vallée : 4 villages, 18 pêcheurs), lakes (trois lacs,
                   six villages, deux patrouilles), random (vallée tirée de la graine), baseline (sans LLM),
                   no_comm, hamlet, drought, ollama (7B), ollama_fast (3B),
                   ollama_open (3B + tev1), groq, data (PostgreSQL + pgvector, stockage objet),
                   demo et demo_ia (la partie de démonstration, avec le faux LLM ou les vrais modèles)
docs/              architecture.md (architecture, communication, tokens, stockage), temps.md (le temps), peche.md (la pêche décidée par le pêcheur),
                   demo/ (vidéos, leurs scripts, descriptif de la solution), uml/ (99 diagrammes UML et leur PDF)
schemas/           schémas JSON versionnés des événements
analysis/          requêtes SQL du rapport (queries.sql pour SQLite, queries_pg.sql pour PostgreSQL)
runs/              runs enregistrés (un exemple fourni)
tests/             tests de cohérence
```

Fichiers de `docs/` cités : [architecture.md](docs/architecture.md), [temps.md](docs/temps.md), [peche.md](docs/peche.md), [demo/](docs/demo/README.md), [uml/](docs/uml/).

## Licence

Licence source-available non commerciale : voir [LICENSE.md](LICENSE.md). Usage commercial sur autorisation écrite du titulaire.
