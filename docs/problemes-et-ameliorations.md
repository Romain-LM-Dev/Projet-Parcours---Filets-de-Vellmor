# Problèmes repérés et améliorations à apporter

Liste de travail : chaque problème avec ce qu'on a mesuré, sa cause dans le code, une piste de correction et la façon de
vérifier qu'il est réglé. On coche la case quand la correction est faite **et** vérifiée sur une partie réelle.

## Principes des corrections

Chaque piste ci-dessous respecte ces règles. Une correction qui les enfreint n'en est pas une.

- **L'IA décide ; le moteur compte et applique la physique.**
  - Aucune correction ne fait choisir le moteur à la place d'un agent.
  - Quand une réponse est inutilisable, on donne à l'agent une seconde chance : une nouvelle demande, ou son réflexe, ou la
    règle de son archétype. On ne la remplace jamais par une « bonne » valeur.
- **Donner à l'agent l'occasion de réfléchir plutôt que l'empêcher d'agir.** Si un agent enfreint une règle sans y avoir
  pensé, on l'envoie réfléchir au bon moment ; on ne bloque pas sa sortie.
- **Ne pas retoucher les invites pour obtenir un comportement.** Une invite donne des faits du monde. Avant d'en changer
  une, on mesure son effet par une comparaison (avec et sans), sur plusieurs parties.
- **Garder le monde cohérent.** Une règle du monde vit à plusieurs endroits à la fois : le code, le corpus que lisent les
  IA, le README, les tests et les textes de Godot. On la change partout, ou nulle part.

## D'où viennent ces constats

Les trois parties du 2 décembre 2026, toutes jouées par l'IA réelle et passées par Kafka, PostgreSQL et MinIO :
- modèles Qwen 2.5 3B et 1,5B, avec le réflexe tev1 (preset `ollama_open`) ;
- même graine (42) pour les trois.

| Partie | Lacs | Pêcheurs | Villages | Veillée | Saisons |
| --- | --- | --- | --- | --- | --- |
| `20261202-154308-n8-s42-data_open` | 1 | 8 | 4 | conseil des élus de la vallée | 10 |
| `20261202-175916-n8-s42-v2612_2lacs` | 2 | 8 | 4 | conseil des élus de la vallée | 10 |
| `20261202-183559-n12-s42-v2612_3lacs` | 3 | 12 | 6 | une veillée par village (`hamlet`), sécheresse en saison 4 | 10 |

| Ce qu'on compte | 1 lac | 2 lacs | 3 lacs |
| --- | --- | --- | --- |
| Décisions de sortie des pêcheurs à IA | 253 | 254 | 435 |
| Réponses coupées, illisibles, reprises par le réflexe | 0 (1 délai dépassé) | 31 | **114 (26 %)** |
| Valeurs bornées (prise hors limites) | 6 | 21 | 41 |
| Plans de saison des IA collés à leur plafond physique (≥ 95 %) | 40 % | 52 % | **66 %** |
| Infractions aux règles votées | 9 | 0 | **74** |
| Répliques refusées car « déjà dites », puis redemandées | 32 | 28 | 40 |
| Pêcheurs réduits au silence après une seconde répétition | 11 | 9 | 17 |
| Règles adoptées | 5 | 7 | 35 |
| … dont adoptées par une seule voix | 0 | 0 | **25** |
| Stock final (part de la capacité) | 98 % | 87 % | 70 % |

Pour refaire ces comptes sur une nouvelle partie, on lit dans `runs/<id>/events.jsonl` :
- les événements `incident` (champ `handled_by`) ;
- les événements `decision` (champs `system` et `routing`) ;
- les événements `catch` (champs `requested`, `landed` et `breach`).

Ce sont les mêmes lignes dans la table `events` de PostgreSQL.

## Ordre de correction conseillé

1. **P7, puis P1, puis P13** : les reprises par réflexe. On garde d'abord le texte des réponses ratées (P7), sans quoi on
   ne voit pas la cause de P1. P13 est le réflexe qui enfreint les règles sans y avoir pensé.
2. **P2, P11 et P3** : la physique à plusieurs lacs. Les trois touchent le même calcul, ce qu'un bateau peut prendre dans
   un lac.
3. **P5 et P4** : les veillées de village, leurs décisions et leur affichage.
4. **P12** : le réglage de l'équilibre des lacs. On le fait après P2 et P11, qui changent les prises.
5. **P6**, puis l'outillage (P8 à P10).

## Décisions du 2 décembre 2026

Validées une à une avec l'utilisateur. **Elles priment sur les pistes de chaque problème** : quand une piste dit autre
chose, c'est la décision qui vaut.

### Réflexe et réponses des IA

- **P7 puis P1.**
  - On garde d'abord le texte complet des réponses ratées (`runs/<id>/s2_failures.jsonl`).
  - On relève ensuite le plafond de réponse d'une sortie selon le nombre de lacs, d'après ce que montre ce journal.
- **P13.** La décision passe à la réflexion (système 2) dans les deux cas : quand les sorties prévues au plan sont faites,
  et quand la limite de sorties d'une règle est atteinte. Le moteur ne bloque aucune sortie.
- **P3.**
  - Au-delà d'une fois et demie la limite, on fait une seconde demande au même modèle, en lui rappelant ce que son bateau
    porte.
  - Un léger dépassement reste borné sans rien dire.
- **P6.** Les trois changements :
  - on ne compare qu'à ce que le pêcheur a pu entendre ;
  - on ne cite jamais une réplique hors de sa portée ;
  - un pêcheur peut maintenir sa position si la règle en jeu n'a pas changé.

### Physique à plusieurs lacs et équilibre

- **P2.** Un seul calcul de « ce qu'une sortie peut rapporter dans ce lac », utilisé dans l'invite et dans la borne, pour
  la sortie comme pour le plan.
- **P11.** Une réserve pêchable commune par lac et par saison, égale à `hold_fraction` × le stock d'ouverture. Locaux et
  visiteurs y puisent.
- **P12.**
  - `hold_fraction` passe à **0,8 par défaut**. On le vérifie sur 3 parties une fois P2 et P11 faits.
  - On met à jour tous les textes qui disent que la part pêchable est « la moitié » : la config, les commentaires et
    docstrings du moteur, la doc. Le « repère des anciens » sur le niveau du lac, lui, ne change pas : c'est une autre
    moitié.
  - On ajoute les indicateurs de retenue : la part des plans collés au plafond, et le rapport « prises / rendement
    durable ».
  - On ajoute un interrupteur de configuration pour jouer avec et sans les chiffres par pêcheur du repère des anciens, et
    mesurer leur poids.
  - **Écarté** : le scénario « exigeant » (r = 0,6).

### Veillées de village (mode `hamlet`)

- **Composition.** Au moins 3 pêcheurs par village. La validation de la configuration et le lanceur avertissent sinon.
- **Coutume.** On garde « au moins la moitié des présents » ; pas de majorité stricte.
- **Exclusions.**
  - Une veillée qui exclut un pêcheur **de son village** l'exclut partout.
  - Si elle exclut un pêcheur **d'un autre village**, l'exclusion ne vaut que **sur sa rive**.
  - La réautorisation a la même portée.
  - **Décisions contraires : chacun chez soi.** Chaque décision ne vaut que là où elle s'applique. Son village l'exclut
    partout, sauf sur la rive d'un autre village qui l'a réautorisé ; un autre village ne peut l'exclure ou le réautoriser
    que sur **sa** rive.
- **Règles d'une veillée de village** (décidé le 2 décembre) :
  - une règle vaut pour les pêcheurs **du village**, où qu'ils pêchent, et **sur sa rive** pour tous ceux qui y pêchent ;
  - une veillée de village ne vote plus de règle pour tout le lac ni pour le large.
- **Un élu par village**, désigné par la même élection qu'au conseil de la vallée, à chaque saison.
- **L'ancien rapporte aux élus les faits d'ordre public** :
  - les mensonges établis, sans nommer les témoins ;
  - les infractions établies ;
  - le bilan du lac, c'est-à-dire sa baisse comparée aux prises déclarées ;
  - les règles et exclusions décidées dans les autres veillées.

  Restent secrets : les soupçons et indices non établis, le nom des témoins, les confidences.
- **L'élu décide** (sa réflexion, ou sa règle d'archétype) de relayer ces faits à sa veillée, ou de se taire. Rien n'est
  forcé.
- **Les pêcheurs peuvent sanctionner un élu qui cache ou déforme.**
  - Ils perdent confiance en lui, ne le réélisent pas, ou proposent de le changer.
  - Ils peuvent le deviner sans passer par lui : par ce qu'ils voient eux-mêmes, ce qui se dit à leur veillée, les
    rumeurs, et leurs échanges avec des pêcheurs d'autres villages.
  - **Contacts entre villages retenus (tous)** : ce qui circule ainsi, ce sont les faits d'ordre public et ce que chacun
    a vu, jamais les secrets. Ces contacts définissent aussi « ce qu'il a pu entendre » pour P6.
    - **Sur un lac partagé** : deux pêcheurs de villages différents qui pêchent le même jour sur le même lac échangent
      quelques mots.
    - **Au marché** : à la vente des prises, ce qui est public dans un village peut passer à un autre.
    - **Rumeurs** : celles du moteur circulent d'un village à l'autre.
    - **Visiteurs** : celui qui pêche dans le lac d'un autre village rapporte ce qu'il y a vu et entendu.

#### Conception retenue pour le mode village

Validée le 2 décembre 2026. En mode `valley` (conseil des élus), rien ne change.

1. **Diffusion restreinte.**
   - Aujourd'hui, `establish` (mensonge ou infraction établis), `close_sanctions` (exclusions) et le bilan du lac font
     retenir le fait à **tous** les agents de la vallée.
   - En mode village, ces faits vont seulement :
     - à la personne concernée, qui est toujours prévenue d'une décision qui la vise ;
     - à l'ancien et à ceux de sa veillée ;
     - aux élus, avant les veillées.
   - Les décisions d'une veillée (règles, exclusions) vont à ses participants et à la personne visée. L'ancien les apprend
     à la fin des veillées et les fait porter aux élus pour la saison suivante.
   - La patrouille reste connue de tous, puisque tout le monde la voit sur le lac.
2. **Élus.**
   - `elect` tourne aussi en mode village, à chaque saison, avec les mêmes bulletins.
   - Les textes de l'élection disent « l'élu de ton village, à qui l'ancien fait porter les faits », et non plus « le
     conseil de la vallée ».
   - Le texte du monde du mode village dit cette coutume, pour que tous la connaissent.
3. **Le relais de l'élu est explicite.**
   - À sa veillée, l'élu reçoit la liste des faits que l'ancien lui a fait porter.
   - Un champ de sa réponse dit lesquels il rapporte : aucun, certains ou tous. Son message reste libre.
   - Un élu à règles relaie selon son archétype.
   - Ceux de sa veillée retiennent les faits rapportés (« notre élu nous a rapporté… »).
4. **Rencontres entre villages.** Jamais de secrets.
   - **Sur un lac** (visiteurs compris) : deux pêcheurs de villages différents qui pêchent le même jour sur le même lac.
     Au plus une rencontre par pêcheur et par saison.
   - **Au marché** : les villages d'un même lac partagent un marché. Une rencontre par pêcheur et par saison, à la vente,
     avec un pêcheur d'un autre village de ce lac.
   - **À chaque rencontre, chacun réfléchit** (une courte question à son modèle ; un agent à règles suit son
     archétype) : il dit un fait d'ordre public qu'il connaît, ou une chose qu'il a vue lui-même, ou rien. L'autre le
     retient (« au marché, X de Y m'a dit… »).
   - Ordre de grandeur du coût : jusqu'à environ 4 appels de plus par pêcheur et par saison.
   - Les limites de rencontres se règlent dans la config (`scenario.contacts`).
   - Les rumeurs ne changent pas : les annonces du joueur sont déjà entendues de tous.
5. **Soupçon envers l'élu.**
   - Quand un pêcheur apprend par une rencontre un fait que son élu avait reçu avant la veillée et n'a pas rapporté (le
     champ du point 3), le moteur le lui dit comme un fait. Par exemple : « Ce fait avait été porté à notre élu X avant la
     veillée de la saison N ; X ne l'a pas rapporté. »
   - Le jugement reste le sien : sa confiance, son vote à l'élection suivante, ou une exclusion.
6. **Exclusions par rive.**
   - Une exclusion d'un pêcheur de son propre village vaut partout ; c'est le `banned` global d'aujourd'hui.
   - Celle d'un pêcheur d'un autre village vaut sur la rive du village qui l'a votée. Il faut une nouvelle table
     (pêcheur, village) → exclu ou réautorisé, qui suit la règle « chacun chez soi ».
   - Pêcher sur une rive interdite est une sortie en cachette, comme aujourd'hui pour un interdit.
   - L'invite le dit comme un fait, et les agents à règles l'évitent.
7. **Composition.** Si un village compte moins de 3 pêcheurs en mode village, la validation de la configuration et le
   lanceur Godot avertissent.
8. **P6.**
   - On ne compare une réplique qu'aux répliques des veillées où le pêcheur était présent, saison en cours et saison
     précédente.
   - La relance ne cite que celles-là.
   - Une répétition de soi-même d'une saison passée est acceptée si sa proposition (type et valeur) est la même :
     il maintient sa position.
9. **Godot.** Afficher :
   - les élus du mode village ;
   - le relais de l'ancien aux élus et ce que chaque élu rapporte ;
   - les rencontres (lac, marché) ;
   - les exclusions par rive ;
   - l'avertissement de composition dans le lanceur.
10. **Schéma et documentation.**
    - Il faut de nouveaux événements, ou de nouveaux champs : le relais aux élus, ce qu'un élu rapporte, une rencontre,
      une exclusion par rive.
    - Ils s'ajoutent au schéma v2 et à la documentation : README, `docs/architecture.md`, `docs/uml/` avec le
      dictionnaire et les diagrammes de séquence, `corpus/coutumes-de-la-veillee.md` pour la coutume des élus de
      village.

### Godot et outillage

- **P4.** On retient :
  - la scène de la veillée pour chaque village, avec un moyen simple de **passer d'une veillée en cours à l'autre** et de
    la suivre en direct ;
  - le village sur chaque réplique du fil ;
  - le retour chez eux des seuls participants.

  **Écarté** : la caméra qui suit la veillée qui parle. **À évaluer** : un fil par village. Il ne se fait que s'il ne pose
  pas de difficulté technique, sinon on garde un seul fil avec un filtre par village.
- **P8.** Au démarrage, le batch vérifie que les services `indicators` et `store` tournent. S'ils manquent, il les lance
  lui-même, et n'arrête à la fin que ceux qu'il a lancés.
- **P9.** On surveille seulement.
- **P10.** Pendant un batch, Godot grise les commandes avec une explication.

---

## P1 — Avec plusieurs lacs, les réponses sont coupées et le réflexe reprend la main

- [x] Corrigé et vérifié — commit `c329b1c` ; partie réelle `verif-village` (mode village, 3 lacs, 12 pêcheurs en 4 villages de 3, 4 saisons, Qwen + tev1, lancée par `batch --bus kafka`) : aucune réponse coupée (22 à la vérification précédente, 114 dans la partie d'origine).

**Gravité : haute.** C'est la principale source des « reprises par réflexe ».

**Constat.**
- Le nombre de réponses illisibles passe de 0 avec 1 lac à 31 avec 2 lacs, puis 114 avec 3 lacs.
- Elles touchent toutes l'appel `catch` (la décision d'une sortie), et les deux modèles (3B et 1,5B).
- Les 145 réponses concernées s'arrêtent **toutes à exactement 125 jetons**, ce qui est le plafond
  `BRIEF_MAX_TOKENS["catch"]` ([prompts.py:35](../filets/prompts.py#L35)). La réponse est donc tronquée et son JSON ne se
  ferme jamais.
- Le plan de saison (plafond 150) n'est pas touché.

**Ce que ça coûte.**
- Avec 3 lacs, une décision de sortie sur quatre est finalement prise par le réflexe : un appel perdu, puis un second appel.
- Le réflexe garde le lac de son plan ([agents.py:325-326](../filets/agents.py#L325-L326)). Le choix de lac que Qwen
  venait de faire est donc perdu, et c'est justement la décision qui compte avec plusieurs lacs.
- La justification du pêcheur est remplacée par « Réflexe (système 1…) ».

**Cause.**
- Le schéma de réponse à plusieurs lacs ajoute le champ `lac` ([prompts.py:415-416](../filets/prompts.py#L415-L416)).
- L'invite demande aussi de peser les routes et leurs coûts dans la justification
  ([prompts.py:549-550](../filets/prompts.py#L549-L550)). 125 jetons ne suffisent plus.
- **Cause établie grâce à P7** (partie `verif-corrections-3lacs`, 22 réponses coupées, toutes à 125 jetons).
  - La justification n'y est pour rien : Ollama la limite bien à 160 caractères (131 à 164 observés).
  - Les réponses font 280 à 330 caractères, mise en forme JSON comprise (retours à la ligne, indentation). Elles sont
    coupées **dans le dernier champ** (`declaration`) ou juste avant l'accolade finale : il ne manque que 5 à 20 jetons.
  - C'est le champ `lac`, présent seulement avec plusieurs lacs, qui fait déborder. La longueur ne dépend pas du nombre
    de lacs : une marge fixe suffit quand il y en a plusieurs.

**Pistes.**
1. Garder d'abord le texte complet des réponses ratées (P7), puis rejouer quelques sorties à 3 lacs.
2. Faire dépendre le plafond du nombre de lacs, par exemple 125 + 40 par lac en plus, ou le relever à 200 pour `catch`
   en multi-lacs. Le coût est faible : c'est le plafond, pas la longueur réelle.
3. Selon ce que montre P7, corriger ce qui gonfle la réponse, par exemple un nombre écrit avec trop de décimales.
4. On ne recolle pas une réponse à moitié lue. Une décision vient entière de la réflexion, ou entière du réflexe.

**Vérification.** Rejouer la configuration à 3 lacs sur 3 saisons : moins de 2 % de réponses illisibles, et des choix de
lac qui restent des décisions de Qwen (`system: S2`).

---

## P2 — Une sortie dans un autre lac est bornée par ce qui reste dans son propre lac

- [x] Corrigé et vérifié — commit `b93066f` ; partie réelle `verif-corrections-3lacs` (3 lacs, 12 pêcheurs, 3 saisons, Qwen + tev1) : plus aucune borne `[0, 0]`, 4 bornages en 3 saisons (41 en 10 saisons avant).

**Gravité : haute.** C'est un défaut de calcul, et la majorité des bornages en multi-lacs.

**Constat.**
- Avec 2 lacs, 16 des 20 bornages de `prise` portent sur une sortie vers un autre lac que le sien. Avec 3 lacs, c'est 19
  sur 27.
- Dans 4 cas, la borne est `[0, 0]` : le pêcheur part ailleurs et ne peut rien y prendre.

**Cause.**
- Pour une sortie, la borne vaut `min(cale, there["hold"], state["boat_capacity"])`
  ([agents.py:330](../filets/agents.py#L330)).
- Or `state["boat_capacity"]` est ce qui lui reste de sa part dans **son** lac, après ce qu'il a déjà pris
  ([world.py:1321-1328](../filets/world.py#L1321-L1328), puis [1367](../filets/world.py#L1367) et
  [1389](../filets/world.py#L1389)).
- Un pêcheur qui a épuisé sa part chez lui, et part ailleurs pour cette raison, est donc bloqué à zéro dans l'autre lac.
- De plus, l'invite lui annonce pour l'autre lac `o["hold"]` : sa part **de la saison** là-bas
  ([world.py:475](../filets/world.py#L475), [prompts.py:497](../filets/prompts.py#L497) et
  [558](../filets/prompts.py#L558)). Ce chiffre ne tient compte ni de la cale d'une sortie ni de ce qu'il a déjà pris.
  Le modèle vise le chiffre annoncé, et le moteur le coupe.

**Piste.** Calculer une seule fois « ce qu'une sortie peut rapporter dans ce lac », et s'en servir à la fois dans l'invite
et dans la borne. Une sortie dans un autre lac est bornée par sa cale d'une sortie et par sa part restante **de ce
lac-là**. [`World.trip_left`](../filets/world.py#L1544) calcule déjà cette part : il suffit d'y ajouter la cale. Le plan
de saison ([agents.py:227](../filets/agents.py#L227)) doit suivre la même logique. Si on la corrige en même temps que
P11, la part d'un lac tient compte des visiteurs.

**Vérification.**
- Un test moteur : un pêcheur dont la part est épuisée dans son lac peut encore prendre sa cale dans un autre lac plein.
- Sur une partie à 2 lacs : plus de bornage `[0, 0]`, et moins de la moitié des bornages actuels.

---

## P3 — Une valeur absurde est ramenée au maximum, ce qui pousse à la surpêche

- [x] Corrigé et vérifié — commit `b93066f` ; partie réelle `verif-corrections-3lacs` (3 lacs, 12 pêcheurs, 3 saisons, Qwen + tev1) : 5 secondes demandes ; 3 pêcheurs ramènent d'eux-mêmes leur prise à 0, un autre change de lac, un dernier maintient et la borne physique s'applique.

**Gravité : moyenne.**

**Constat.**
- Avec 3 lacs, il y a eu 14 bornages du plan de saison (`prise_saison`), surtout avec le modèle 1,5B. Exemple :
  `prise_saison 49.0 hors de [1, 4.75]` : le modèle a donné le stock du lac au lieu de sa part.
- [`_bound`](../filets/agents.py#L162-L168) ramène la valeur à la borne haute. Le pêcheur planifie alors **le maximum
  permis**, alors que sa réponse venait d'une erreur de lecture, pas d'une envie de tout prendre.

**Pistes.**
- Un léger dépassement reste borné sans rien dire, comme aujourd'hui : son bateau ne porte pas plus, c'est la physique.
- Une valeur très au-delà de la borne, par exemple plus d'une fois et demie, est un malentendu. On fait alors **une seconde
  demande au même modèle**, en lui rappelant ce que son bateau peut porter sur la saison, sur le modèle de la relance des
  répliques répétées ([agents.py:394-406](../filets/agents.py#L394-L406)). C'est l'agent qui corrige son chiffre ; s'il
  maintient une valeur trop haute, la borne physique s'applique.

**Vérification.** Après correction, les incidents d'une partie à 3 lacs montrent des secondes demandes, et les plans
ramenés à leur plafond depuis une valeur absurde disparaissent presque.

---

## P4 — Les veillées de village ne s'affichent pas dans Godot (essai à 3 lacs)

- [x] Corrigé et vérifié — commits `18194d9`, `4a13c81` ; capture du rejeu de `verif-village` : la veillée de village s'ouvre dans sa scène, avec un bouton par village en veillée et l'étoile de l'élu.

**Gravité : haute pour la démonstration.** C'est ce qu'on a vu à l'écran pendant l'essai à 3 lacs.

**Constat.**
- La partie à 3 lacs était configurée en `communication: hamlet`, une veillée par village. Les deux autres utilisaient
  le conseil des élus de la vallée.
- Côté moteur, les veillées ont bien eu lieu : 60 veillées, des répliques, 35 règles adoptées.
- C'est leur **affichage** qui manque :
  - La scène de la veillée (le salon) ne s'ouvre **que pour la vallée** : `set_salon` teste `assembly_scope == "valley"`
    ([world_view.gd:631-635](../godot/scripts/world_view.gd#L631-L635)). Une veillée de village n'allume qu'un feu et
    rassemble les pions sur la carte ([world_view.gd:1299-1311](../godot/scripts/world_view.gd#L1299-L1311)).
  - Les 6 veillées s'ouvrent à la même minute (J25 18:00) et se ferment ensemble (J29 00:00). La caméra ne glisse que
    vers la première (Ostrel), et un seul bandeau s'affiche.
  - Dans le fil d'événements, les répliques des 6 veillées s'entremêlent **sans le nom du village**
    ([main.gd:998-1003](../godot/scripts/main.gd#L998-L1003)). On ne sait pas qui parle à qui.
  - Le bandeau « Pas d'accord ce soir » n'existe que pour la vallée
    ([world_view.gd:1314-1315](../godot/scripts/world_view.gd#L1314-L1315)).
  - À la fin d'**une** veillée de village, tous les pions rentrent chez eux et toutes les bulles s'effacent
    ([world_view.gd:1324-1330](../godot/scripts/world_view.gd#L1324-L1330)). Cela ne se voit pas aujourd'hui, parce que
    les veillées finissent toutes ensemble, mais ce serait faux sinon.

**Pistes.**
- Ouvrir la scène de la veillée aussi pour un village : celui du pêcheur sélectionné, ou par défaut celui de l'ancien.
  Ajouter un sélecteur des villages en veillée.
- Ajouter le village à chaque réplique du fil, par exemple « [Ostrel] Maëlle → tous ».
- Faire suivre à la caméra la veillée qui parle.
- Ne ramener chez eux que les participants de la veillée qui se termine.

**Vérification.** Rejouer la partie à 3 lacs dans Godot, ou la relire avec `replay`. À chaque soirée de veillée, on doit
pouvoir ouvrir la veillée d'un village et lire ses répliques, avec le village affiché dans le fil. Tests Godot :
`salon_test.gd`, à compléter d'un cas `hamlet`.

---

## P5 — Dans les veillées de village, une ou deux voix décident des règles et des exclusions

- [x] Corrigé et vérifié — commits `408a5d5`, `439ec8f`, `cb0d18a`, `8b20143` ; partie réelle `verif-village` (mode village, 3 lacs, 12 pêcheurs en 4 villages de 3, 4 saisons, Qwen + tev1, lancée par `batch --bus kafka`) : 16 élections, 16 relais de l'ancien (64 faits), 35 faits rapportés par les élus, 25 rencontres (15 sur un lac, 10 au marché), 1 doute envers un élu ; toutes les règles à la portée du village, aucune adoptée par une seule voix. Les exclusions par rive ne sont vérifiées que par les tests : aucune exclusion n'a été votée dans la partie.

**Gravité : haute pour le sens de l'expérience.**

**Constat sur les règles.**
- Avec 12 pêcheurs répartis dans 6 villages, chaque veillée réunit 2 pêcheurs (plus l'ancien à Bramois).
- Le seuil d'adoption est « au moins la moitié » : `n_for * 2 >= len(voters)`
  ([world.py:2710-2714](../filets/world.py#L2710-L2714)). À 2 votants, la voix de l'auteur suffit.
- Résultat : **25 règles sur 35 adoptées par une seule voix**, presque une par village et par saison.
- Les règles changent sans cesse. À Ostrel, par exemple, la limite de sorties passe de 3 à 2 puis revient à 3.

**Constat sur les exclusions.**
- Une exclusion suit le même seuil ([world.py:2410-2414](../filets/world.py#L2410-L2414)), et celui qu'elle vise ne vote
  pas. Dans un village de 2, l'autre pêcheur l'exclut donc seul : par exemple, F07 exclut F01 en saison 1, à 1 votant.
- **La veillée d'un village juge des pêcheurs d'autres villages**, absents et sans défense. En saison 2, Ostrel exclut
  F06 et Bramois l'exclut aussi ; en saison 3, Tilque le réautorise. Les exclusions changent selon le village qui a voté le
  dernier.

**Autres faits liés.**
- L'ancien n'assiste qu'à la veillée de Bramois ([config/hamlet.yaml:1](../config/hamlet.yaml#L1)). Il ne relate donc les
  indices (patrouille, témoins) qu'à Bramois.
- Tilque, deux pêcheurs à règles, n'a jamais rien proposé.
- La configuration demandait `council: delegates`, ce qui ne joue pas en mode `hamlet` : aucune élection n'a eu lieu.

**Ce qu'il ne faut pas faire sans le décider.** « Au moins la moitié des pêcheurs présents » est une **coutume du monde**.
Les IA la lisent dans le corpus ([corpus/coutumes-de-la-veillee.md:11](../corpus/coutumes-de-la-veillee.md#L11)). Elle
est aussi décrite dans :
- [README.md](../README.md), lignes 256, 416, 522 et 547 ;
- [docs/architecture.md:95](architecture.md#L95) et [docs/recapitulatif.md:793](recapitulatif.md#L793) ;
- le moteur ([world.py](../filets/world.py), lignes 10, 2414, 2710 et 2912) ;
- Godot ([world_view.gd:1315](../godot/scripts/world_view.gd#L1315)) ;
- les tests ([tests/test_game_rules.py](../tests/test_game_rules.py)).

Passer à une majorité stricte changerait aussi le conseil de la vallée : il faudrait 5 voix sur 8 au lieu de 4. C'est
possible, mais c'est un changement de monde à faire partout à la fois.

**Pistes, de la moins à la plus intrusive.**
1. **Composer les scénarios `hamlet` avec au moins 3 pêcheurs par village**, idéalement 4 : moins de villages, ou plus de
   pêcheurs. Aucune règle du monde ne change. La validation de la configuration et le lanceur signalent une veillée prévue
   avec moins de 3 participants.
2. **Borner la portée d'une exclusion à celle de la veillée** : un village ne juge que ses propres pêcheurs, ou bien
   l'exclusion ne vaut que sur sa rive. C'est à décider ; le corpus et le README devront le dire.
3. Décider où l'ancien relate les indices dans les autres villages : un messager, ou un relais par le délégué.
4. Seulement si on le décide : une majorité stricte, appliquée partout (voir la liste ci-dessus).

**Vérification.** Sur une partie `hamlet` composée selon la piste 1, aucune règle ni exclusion décidée par une seule
voix, et aucune exclusion votée hors de la portée de la veillée.

---

## P6 — La relance « réplique déjà dite » fait fuiter les autres veillées et coûte des appels

- [x] Corrigé et vérifié — commit `439ec8f` ; partie réelle `verif-village` (mode village, 3 lacs, 12 pêcheurs en 4 villages de 3, 4 saisons, Qwen + tev1, lancée par `batch --bus kafka`) : les 17 relances citent toutes une réplique de la même veillée.

**Gravité : moyenne.** Le défaut d'information est réel en mode `hamlet`.

**Constat.**
- Chaque partie compte 28 à 40 relances, soit un appel de plus à chaque fois, et 9 à 17 pêcheurs réduits au silence.
- [`World.repeated_line`](../filets/world.py#L2219-L2231) compare la réplique à **toutes** les répliques de la partie :
  tout village, toute saison.
- **Fuite d'information.** Avec 3 lacs, 23 des 56 reproches « déjà dite » citent une phrase dite dans **un autre
  village**. Or le message de relance ([prompts.py:715-719](../filets/prompts.py#L715-L719)) donne le texte, son auteur
  et la saison. Le pêcheur apprend ainsi ce qui s'est dit dans une veillée où il n'était pas, ce que le mode `hamlet` doit
  justement empêcher.
- Dans 27 cas sur 56, le pêcheur se répète lui-même d'une saison à l'autre, par exemple « Je maintiens la règle de 2 t… ».
  C'est souvent légitime quand sa position n'a pas changé.
- Chaque réplique est comparée par `difflib` à toutes les répliques déjà dites. Le coût grandit avec la partie.

**Pistes.**
- Ne comparer qu'à ce que le pêcheur a pu entendre : même veillée ou même portée, saison en cours et saison précédente.
- Ne jamais citer une réplique ni son auteur hors de sa portée.
- Accepter qu'un pêcheur maintienne sa position si la règle en jeu n'a pas changé.

**Vérification.** Sur une partie `hamlet`, aucune relance ne cite une réplique d'un autre village, et les relances
diminuent nettement.

---

## P7 — Le texte des réponses ratées n'est gardé nulle part

- [x] Corrigé et vérifié — commit `7ee261c` ; partie réelle `verif-corrections-3lacs` (3 lacs, 12 pêcheurs, 3 saisons, Qwen + tev1) : `s2_failures.jsonl` garde les 31 réponses ratées en entier (c'est lui qui a donné la cause de P1).

**Gravité : moyenne.** C'est un préalable à P1.

**Constat.**
- L'incident `unparseable` ne garde que les 200 premiers caractères de la réponse
  ([agents.py:128-130](../filets/agents.py#L128-L130)).
- `s1_calls.jsonl` ne garde que les appels du réflexe, et aucun journal ne garde les réponses de Qwen.
- On voit donc qu'une réponse est coupée à 125 jetons, mais pas ce qui l'a remplie.

**Piste.** Écrire le texte complet de toute réponse illisible ou bornée dans `runs/<id>/s2_failures.jsonl`, avec l'appel,
le modèle et le nombre de jetons. Le même format que `s1_calls.jsonl` permettrait d'en faire un banc d'essai
(`bench-reflexe`).

**Vérification.** Une partie courte avec au moins une réponse illisible laisse son texte complet dans ce fichier.

---

## P8 — `batch --bus kafka` dépend de services lancés à la main

- [x] Corrigé et vérifié — commit `a0cd38e` ; partie réelle `verif-village` (mode village, 3 lacs, 12 pêcheurs en 4 villages de 3, 4 saisons, Qwen + tev1, lancée par `batch --bus kafka`) : le batch a lancé indicators et store, les 3 141 événements sont tous archivés, puis il les a arrêtés.

**Gravité : basse** (outillage).

**Constat.** Il faut lancer à côté du batch les services `indicators` (obligatoire) et `store`. Sans le service
d'indicateurs, le batch attend 5 minutes **après la première partie**, puis s'arrête
([cli.py:247-257](../filets/cli.py#L247-L257)) : on perd la première partie jouée.

**Piste.** Vérifier au démarrage du batch que le groupe de consommateurs des indicateurs est actif, et sinon s'arrêter
tout de suite avec la commande à lancer. Autre possibilité : lancer les services depuis le batch.

---

## P9 — Avertissements Kafka des consommateurs (`store`, `bridge`)

- [x] Analysé — partie réelle `verif-village` (mode village, 3 lacs, 12 pêcheurs en 4 villages de 3, 4 saisons, Qwen + tev1, lancée par `batch --bus kafka`) : aucune alerte Kafka en 45 min sans tests en parallèle ; celles du 2 décembre venaient de la charge des tests de l'autre session.

**Gravité : basse.** Aucune perte n'a été constatée.

**Constat.**
- Les services `store` et `bridge` ont écrit `RequestTimedOutError`, puis « Heartbeat session expired - marking
  coordinator dead » (groupe `filets-store`). Le phénomène est apparu pendant que l'autre session lançait sa suite de
  tests sur le même Kafka.
- PostgreSQL contient pourtant exactement les événements des journaux locaux pour les trois parties, MinIO a ses 4
  archives par partie terminée, et il n'y a aucun doublon.

**Piste.** Si cela revient hors des tests, régler `session.timeout.ms` et `max.poll.interval.ms` des consommateurs, et
suivre le retard (lag) des groupes dans Kafka UI.

---

## P10 — Pendant un batch, les boutons de pilotage de Godot ne font rien, sans le dire

- [ ] Corrigé et vérifié — corrigé (commit `41400ed`) et testé ; pas encore vu à l'écran pendant un batch.

**Gravité : basse.**

**Constat.** Le batch ignore les commandes (`commands=False`, [cli.py:247](../filets/cli.py#L247)). Pause, vitesse et
injections restent pourtant actives dans Godot.

**Piste.** Que le statut du moteur annonce une partie de batch, et que Godot grise alors les commandes avec une
explication.

---

## P11 — Les visiteurs pêchent en plus de la moitié du stock d'un lac

- [x] Corrigé et vérifié — commit `b93066f` ; partie réelle `verif-corrections-3lacs` (3 lacs, 12 pêcheurs, 3 saisons, Qwen + tev1) : aucun lac ne dépasse la moitié de son stock d'ouverture (au plus 50 %, contre 60 % avant).

**Gravité : haute** : c'est une incohérence de la physique.

**Constat.**
- La règle physique veut qu'en une saison on ne puisse pas prendre plus de la moitié du poisson d'un lac
  (`hold_fraction`).
- Avec 3 lacs, certaines saisons la dépassent :
  - Orsane en saison 2 : 60 % du stock pris. Les pêcheurs du lac ont déjà pris 21,8 t sur 46,3 t (47 %), et les visiteurs
    ajoutent 6,0 t.
  - Brémol en saison 5 : 59 % (3,7 t pour les locaux, 4,3 t pour les visiteurs).
- Les visiteurs font 23 % des prises avec 2 lacs et 26 % avec 3 lacs.

**Cause.**
- La part d'un visiteur est calculée comme s'il était un bateau de plus du lac : elle est divisée par les cales **des seuls
  bateaux du lac** ([world.py:478-488](../filets/world.py#L478-L488) : « la part reste celle des bateaux du lac »).
- Chaque visiteur ajoute donc une part entière **au-dessus** de la moitié.
- Probable effet de bord : un lac dont la flotte locale est petite paie mieux les visiteurs. Avec 2 lacs, Orsane (22 t de
  cales locales, contre 33 t à Vellmor) a reçu 236 sorties contre 137 à Vellmor, et finit à 75 % contre 98 %.

**Piste (physique, sans toucher aux IA).**
- Une réserve pêchable par lac et par saison, égale à `hold_fraction` × le stock de l'ouverture. Toutes les prises, locales
  ou visiteuses, y puisent ; quand elle s'épuise, les sorties rapportent de moins en moins (« le poisson se fait rare »).
- La part annoncée à chacun reste une estimation à l'ouverture.

**Vérification.**
- Un test moteur : deux visiteurs sur un lac plein n'en sortent pas plus que la moitié du stock d'ouverture.
- Sur une partie à 3 lacs, aucune saison ne dépasse 50 % du stock d'ouverture, quel que soit le lac.

---

## P12 — L'équilibre des lacs : surtout tenu par le moteur et ses réglages, pas par les IA

- [x] Décidé — plafond à 0,8 par défaut, indicateurs de retenue, interrupteur du repère des anciens ; scénario « exigeant » écarté.
- [x] Réglé et vérifié — commit `c329b1c` ; partie réelle `verif-village` (mode village, 3 lacs, 12 pêcheurs en 4 villages de 3, 4 saisons, Qwen + tev1, lancée par `batch --bus kafka`) : l'équilibre ne tient plus tout seul. Les IA visent leur plafond (`plans_at_cap` de 56 % à 100 % selon la saison) et pêchent au-dessus du rendement durable (`harvest_msy` de 1,81 à 1,07) ; stock final à 62 % en 4 saisons. L'issue dépend désormais de leurs choix (partie non comparable telle quelle aux parties du 2 décembre : autre composition, 4 saisons).

**Gravité : haute pour ce que l'expérience peut montrer.** Si l'effondrement est impossible, la bonne gestion du lac ne
dit rien des IA.

**Réponse courte.** Dans ces réglages, l'équilibre va presque de soi. Cinq mécanismes le tiennent, et les IA n'y sont pour
une part que dans le premier cas, avec un seul lac.

1. **Même au pire, le lac ne peut pas s'effondrer en 10 saisons.** On a simulé une vallée où chaque bateau prend à
   chaque saison tout ce que le moteur lui permet, avec les formules du moteur : repeuplement logistique, et part de la
   moitié du stock répartie selon les cales. On obtient :

   | Réglage | Stock après 10 saisons, tous au maximum |
   | --- | --- |
   | Actuel (plafond 0,5, repeuplement r = 1,0), tout débarqué | 27 % |
   | Actuel, avec les pertes observées (76 % de ce qui est visé) | 67 % |
   | Sans plafond de la moitié | vide dès la saison 3 |

   Le seuil d'effondrement est à 5 %. Ce plafond de la moitié, proportionnel au stock, agit comme un **quota automatique
   que personne n'a voté**.

2. **Le plafond est souvent ce qui limite les IA.** Entre 40 % (1 lac) et 66 % (3 lacs) des plans de saison des IA sont
   collés à leur plafond physique. Elles visent souvent le chiffre « jusqu'à X t » que l'invite leur donne. Ce n'est donc
   pas toujours leur retenue qui les arrête.
3. **Les prises restent bien en dessous des plans** : 69 à 84 % de ce qui était visé, à cause du temps, de la chance et
   des sorties non faites. C'est un amortisseur que personne ne choisit.
4. **Il n'y a pas de tension économique.** Le besoin de chaque pêcheur (vie, entretien du bateau, dette) va de 1,2 à
   2,7 t par saison, 1,8 t en moyenne. Le lac rend au mieux 3,1 t par pêcheur et par saison : r·K/4, avec 12,5 t de
   capacité par pêcheur. Être raisonnable ne coûte presque rien.
5. **Les invites donnent le calcul tout fait.** Le « repère des anciens » ([prompts.py:240-261](../filets/prompts.py#L240-L261))
   chiffre le surplus au-dessus de la moitié du lac **par pêcheur**, et ce que le lac rend au mieux **par pêcheur**. Sa
   docstring dit qu'il a été ajusté au fil des essais pour que les petits modèles cessent de vider le lac. Ce sont des
   faits du monde, ce qui est cohérent, mais c'est un guidage fort.

**Ce qui revient bien aux IA.**
- Avec un seul lac, le stock n'est jamais descendu sous 86 %. Avec les mêmes pertes, une vallée qui prendrait tout serait
  descendue entre 58 % et 93 % : il y a donc une vraie retenue.
- Avec 3 lacs, les visiteurs et la sécheresse, les lacs sont descendus jusqu'à 51 % (Vellmor), 44 % (Orsane) et 24 %
  (Brémol, 12,2 t sur 50 t en saison 6). Là, la pression a été réelle.

**Pistes (seulement des réglages du monde, sans toucher aux IA).**
1. **Relever le plafond physique `hold_fraction`, de 0,5 à environ 0,8.** Il représente la part du poisson qu'on peut
   attraper en une saison. Simulation à repeuplement inchangé :
   - une vallée qui prend tout finit à 4 % ;
   - une vallée qui pêche selon ses besoins reste vers 100 % ;
   - une vallée qui pêche le surplus des anciens reste vers 72 %.

   L'issue dépendrait alors des choix des IA. Attention : ce plafond fixe aussi le « jusqu'à X t » annoncé dans les invites
   et les bornes. Comme beaucoup d'IA visent ce chiffre, il faut s'attendre à des lacs plus bas. C'est justement ce qu'on
   veut pouvoir observer.
2. **Un scénario « exigeant » à côté du scénario actuel :** repeuplement r = 0,6. Le lac rend alors 1,9 t par pêcheur,
   autant que le besoin moyen. Les nouveaux venus endettés, qui ont besoin de 2,4 à 2,7 t, ne peuvent vivre que si
   d'autres prennent moins : une vraie négociation.
3. **Rendre visible la part de retenue choisie.** Ajouter aux indicateurs la part des plans collés au plafond, et le
   rapport « prises / rendement durable ». La démonstration pourra montrer si la retenue est choisie ou imposée.
4. **Ne pas toucher aux invites pour l'instant.** Si on veut connaître le poids du repère des anciens, on fait une
   comparaison avec et sans ses chiffres par pêcheur, avec un interrupteur de configuration, sur plusieurs parties, et on
   décide ensuite.

Ce qui reste à décider : garder les réglages actuels pour la démonstration, en le disant, ou passer au plafond 0,8 par
défaut.

**Vérification.** Lancer 3 parties par réglage (IA réelle), une fois P2 et P11 corrigés. Comparer le stock final, la part
des plans au plafond et l'adhésion aux règles.

*La simulation est agrégée : pas de parcelles, ni de météo jour par jour, ni de visiteurs. Elle sert à comparer des
réglages, pas à prédire une partie.*

---

## P13 — Le réflexe fait enfreindre les règles et le plan sans que l'agent y ait réfléchi

- [x] Corrigé et vérifié — commit `7ee261c` ; partie réelle `verif-corrections-3lacs` (3 lacs, 12 pêcheurs, 3 saisons, Qwen + tev1) : 14 réflexions « sorties prévues au plan faites » (4 pêcheurs s'arrêtent, 10 ressortent par choix), aucune infraction.

**Gravité : haute** : ce sont les « reprises par réflexe » qui ont des conséquences sociales.

**Constat.**
- Avec 3 lacs, il y a 74 infractions aux règles : 50 sur la limite de sorties par les IA, 7 par des agents à règles, 15
  sur le repos d'un lac et 2 sur les réserves.
- Aux saisons 9 et 10, **aucun** des 10 pêcheurs soumis à une règle ne la respecte (`norm_compliance` = 0).
- Sur les 50 infractions « sorties » des IA, **32 viennent de pêcheurs qui ont fait plus de sorties que leur propre plan**.
  Le plan était raisonnable ; c'est l'exécution qui déborde.
- Exemple : F01, saison 9. Son plan prévoit 4 sorties ; il en fait 6, dont plusieurs décidées par le réflexe avec la
  raison « routine : rien n'a changé depuis ma décision précédente ».

**Cause.**
- Le routage n'envoie la décision de sortie à la réflexion (système 2) que si quelque chose a changé
  ([routing.py:72-85](../filets/routing.py#L72-L85)) : un quota presque atteint, le tonnage du plan atteint, un plan
  impossible à tenir.
- Deux cas manquent : **« les sorties prévues au plan sont faites »** et **« la limite de sorties de la règle est
  atteinte »**. Le réflexe (tev1) décide alors « quand ressortir » comme d'habitude, et l'agent enfreint la règle sans
  avoir pesé la question.

**Ce qui n'est pas un défaut.**
- Les autres infractions sont des choix. F01 écrit par exemple : « Je suis en accord avec la règle de repos du lac…
  Cependant, je tenais à… ». C'est une réflexion, elle se respecte.
- L'agent à règles F06 suit son archétype : « la règle limite les sorties à 2 : il en fait autant qu'avant ».

**Piste (sans rien interdire).** Ajouter ces deux raisons à `season_reasons`. Au moment où une règle ou son plan est en
jeu, l'agent réfléchit (système 2) et décide lui-même : s'arrêter, ou enfreindre en connaissance de cause. Le moteur ne
bloque aucune sortie.

**Vérification.** Sur une partie à 3 lacs, il ne reste presque plus d'infractions « plus de sorties que le plan » décidées
par le réflexe. Celles qui restent portent une justification de système 2.

---

## Réglé pendant les essais (pour mémoire)

- Les parties de batch ne passaient pas par Kafka : ajout de l'option `batch --bus kafka`, avec les services `indicators`
  et `store` (commit `52849dc`).
- Le service `store` plantait sur `cannot drop columns from view` après le retrait de la colonne `mode`. Corrigé par
  `DROP VIEW IF EXISTS v_season_indicators` avant de recréer la vue ([pgstore.py](../filets/pgstore.py),
  [store.py](../filets/store.py)).
