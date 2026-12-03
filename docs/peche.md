# La pêche décidée par le pêcheur

Spécification (décisions de l'utilisateur, 10 novembre 2026). Elle complète [temps.md](temps.md) : l'ordonnanceur, « réfléchir
ne prend pas de temps, agir en prend », restent la base. Elle remplace la prise de saison répartie par le moteur en sorties
fixes : c'est le pêcheur qui décide **s'il** sort, **quand**, **où**, **combien** et **ce qu'il déclare**, par nécessité ou par
envie. Le moteur ne fait qu'appliquer la physique (cale, poisson du lac, météo, durée) et compter.

## Le plan de la saison

À l'ouverture de la pêche, chaque pêcheur réfléchit à sa saison (système 2, le grand modèle ; un agent à règles, sa règle) :
ce qu'il compte prendre en tout, où, ce qu'il compte déclarer, et sa première sortie (quand). Le plan est une intention : il
n'engage pas le moteur, il guide les décisions suivantes et figure dans la mémoire du pêcheur.

## Une sortie, une décision

À l'ouverture, puis à chaque retour, le pêcheur décide sa **prochaine sortie** :

- **quand** : un délai (« dans 2 heures », « demain à l'aube », « dans 3 jours ») ou « plus cette saison » ; il peut ressortir
  le jour même ou ne plus sortir du tout ;
- **où** : le lac et la zone (sa rive, le large, la rive d'un autre village en cachette) ; le coin précis reste la règle de son
  expérience (`spot_of`) ;
- **combien** il vise pour cette sortie, et **courte ou longue** : une sortie courte dure 3 heures de pêche, une longue 7 ; la
  route s'y ajoute (aller et retour vers un autre lac, en heures) ; la nuit, on ne pêche pas (de 21 h à 5 h) ;
- **ce qu'il déclare** de cette sortie à son retour (voir plus bas).

Chaque décision reçoit tout le contexte : sa mémoire et le RAG, ce qu'il voit du lac, la météo du jour, ce qu'il a déjà pris
cette saison, son plan, les règles qui le visent (quota de saison, réserves, repos, sorties, bateau), les rumeurs, ses dettes.

**Qui décide (routage système 1 / système 2).** Le plan de saison est toujours une réflexion (système 2), avec le modèle du niveau du pêcheur (grand ou petit selon son expérience). Une décision de
sortie est confiée au réflexe (tev1) quand rien n'a changé depuis sa décision précédente ; elle revient au grand modèle dès
qu'une raison de réfléchir apparaît : un temps qui change de catégorie (tempête, calme), une rumeur ou un événement nouveau, une
règle nouvelle, le lac qui baisse nettement, un quota de saison presque atteint ou dépassé, une accusation ou un indice contre
lui, un plan rempli ou impossible. Les raisons réutilisent `routing.reasons_to_think`. Un agent à règles décide par la règle
de son archétype.

## La physique d'une sortie

- **Durée** : heures de pêche choisies, plus la route ; l'action commence à la date choisie (ou au plus tôt à l'aube si c'est la
  nuit) et s'achève à son retour. Plusieurs sorties par jour sont possibles.
- **Prise** : la cible de la sortie, multipliée par le rendement du moment (météo, chance, coin de pêche, expérience), dans la
  limite de la **cale** du bateau pour une sortie et de ce que le lac contient autour de la parcelle. La part du poisson de la
  saison (`hold_fraction` partagée entre les bateaux du lac, calculée sur l'instantané d'ouverture) reste un plafond de saison.
  La prise retire son poisson du lac à la fin de la sortie (événement `outing`).
- **Règles** : le quota reste **par pêcheur et par saison** (il se compare au total de la saison, sortie après sortie) ; la règle
  `sorties` plafonne le nombre de sorties de la saison ; réserve, repos et bateau s'appliquent à chaque sortie. Les respecter
  reste la décision du pêcheur ; une sortie qui les enfreint porte `breach`.
- **Ce qu'il peut viser** : un seul calcul, `World.outing_reach`, donne ce qu'une sortie peut rapporter dans ce lac : le moins de sa cale pour une sortie, de sa part de la saison dans ce lac et de ce que le bateau peut encore porter sur la saison (pour le plan : sa part de la saison, bornée par son bateau). Le même chiffre est annoncé à l'IA dans l'invite, qui parle à l'échelle de la sortie (sa route), et appliqué par le moteur. Si la réponse dépasse ce chiffre de plus d'une fois et demie, une seconde demande au même modèle lui rappelle ce que son bateau porte ; un léger dépassement reste borné sans rien dire.
- **Réserve commune** : dans un lac, la part pêchable de la saison est `economy.hold_fraction` (0,8 par défaut) du stock à l'ouverture. C'est une réserve commune où puisent les pêcheurs du lac et ses visiteurs.
- **Fermeture** : aucune sortie ne commence après `fishing_close_day` ; une sortie commencée avant rentre normalement.

## Déclarer à chaque retour

Au retour de chaque sortie, le pêcheur déclare cette sortie à l'ancien (événement `report`, une fois par sortie). Il peut dire
vrai ou cacher une part, sortie par sortie : mentir un peu une fois, ou souvent, ou beaucoup.

- Le moteur garde chaque écart (taille, date, sortie) ; un mensonge est une décision du pêcheur (la tolérance d'arrondi de
  0,05 t reste la seule limite).
- Les **indices** naissent par sortie : un voisin de la même zone voit la barque rentrer chargée, la patrouille contrôle une
  sortie si elle passe là ce jour-là, les comptes du lac à la veillée comparent le total déclaré à ce qui manque.
- Le **jugement** reste celui des autres agents : à la veillée et en fin de saison, chacun pèse ce qu'il sait (combien de fois, de
  combien, contre qui, ce qu'il a vu lui-même) selon son caractère et sa confiance ; l'ancien établit un mensonge sur indices.
  Le moteur ne fixe aucun barème de sanction : un menteur répété et un menteur d'une fois ne sont pas jugés pareil parce que
  les agents voient la différence, pas parce que le moteur la calcule.
- Le fil d'interactions regroupe les retours (une ligne par pêcheur et par jour) pour rester lisible.

## Ce qui change ailleurs

- `economy.outings` ne fixe plus le nombre de sorties : il devient le nombre de sorties qu'un agent à règles prévoit par défaut.
- Les invites : le plan de saison (comme la décision de prise actuelle) et la décision de sortie (courte, même contexte).
- Le narrateur et les indicateurs comptent par sortie et par saison (prises, déclarations, écarts).
- Godot : une barque par sortie (déjà sur `outing`), l'intention du pêcheur (« ressort demain à l'aube ») dans l'inspecteur.

- Le routage envoie la décision à la réflexion (système 2) quand les sorties prévues au plan sont faites, et quand la limite de sorties d'une règle est atteinte. Le moteur ne bloque aucune sortie.
- Avec plusieurs lacs, le plan et la sortie en réflexion rapide ont 40 jetons de plus.
- Le plan porte un champ `cap` (le plafond de prise qu'il annonce). Les indicateurs `plans_at_cap` (part des plans collés à ce plafond) et `harvest_msy` (prises divisées par le rendement durable) mesurent la retenue.
- `scenario.elders_per_fisher: false` retire les chiffres par pêcheur du repère des anciens, pour mesurer leur poids.
- Une réponse illisible ou bornée est gardée en entier dans `runs/<id>/s2_failures.jsonl`.

## Choix faits (brief 1 : le plan, les sorties, la physique)

Ce que la spécification laissait ouvert, tel que le moteur le fait.

- **La cale d'une sortie** (`World.cale_of`) : `boat_cap × 1,5 / economy.outings × heures / 7`. Le `boat_cap` actuel est la prise maximale d'un
  bateau pour toute la saison ; une sortie longue (7 h) en porte donc un sixième plus une marge de moitié (une chaloupe de 7 t : 1,75 t), une
  courte (3 h) 3/7 de cela. Pourquoi : les bateaux ne changent pas, le total d'une saison reste borné comme avant (par `boat_cap` et par
  `hold_fraction`, dans `World.trip_left`), et la marge laisse une bonne journée rapporter plus que la moyenne. Plafonds de la prise d'une
  sortie : sa cible × rendement × coin, la cale, ce qui reste de la part du lac (le moindre de `hold_of` sur l'instantané d'ouverture et de
  `boat_cap`, moins ce qu'il a pris), et le poisson de la parcelle.
- **Le plan et la première sortie** : le plan est une décision `decision_type: "plan"` (toujours une réflexion, système 2, du modèle de son niveau ; une règle pour un agent à
  règles), à l'horizon du jour de départ du pêcheur. Il porte aussi la première sortie : « quand » (`premiere_sortie`), la cible
  (`prise_saison` ÷ le nombre de sorties prévu), le lac et le lieu, une sortie longue. Il n'y a donc pas de seconde décision à l'ouverture. Les
  décisions suivantes sont `decision_type: "catch"`, une par retour, et lisent le plan (`agent.plans`, son résumé dans le contexte et la
  mémoire).
- **Les mots du « quand »** (`rules.QUAND`) : « tout de suite », « dans 3 heures », « dans 6 heures », « demain à l'aube », « dans 2 jours »,
  « dans 4 jours », « dans 8 jours », « plus cette saison ». Un mot inconnu vaut « tout de suite ». Une prise visée sous 50 kg vaut « plus cette
  saison » (rien à prendre). Un agent à règles (et le faux LLM) répartit ce qui reste à prendre sur les sorties qui lui restent et place la
  suivante pour que toutes tiennent avant la fermeture.
- **La nuit** : on ne pêche pas de 21 h à 5 h ; la pêche commence à `t + délai + route`, et si cet instant tombe de nuit ou si la pêche
  finirait après 21 h, elle commence à l'aube suivante (`World.fishing_start`). La route d'un autre lac se fait de nuit comme de jour.
  Plusieurs sorties le même jour sont donc possibles (5 h–8 h, 8 h–15 h…).
- **Fermeture, veillée** : une sortie ne part pas après `fishing_close_day` et ne doit pas rentrer après `assembly_day` ; sinon elle n'a pas
  lieu et la pêche s'achève (bilan, vente, déclaration au dernier retour : la déclaration reste celle de la saison, voir le brief 2).
- **Le poisson sort du lac au retour** (début de la pêche + heures + route retour), événement `outing` à cet instant (`day` : début de la pêche,
  `hours`). La route coûte `economy.travel_cost` × 2 × jours à chaque sortie faite (et non plus à la saison).
- **Chance** : la forme de la saison (tirée une fois, prolongée d'une saison à l'autre) et la forme de la sortie, tirée pour son numéro dans la
  saison (`World.outing_row`) : plus de suite d'une sortie à l'autre. `World.outings` ne sert plus qu'à `apply_catch` (la saison d'un coup, pour
  les tests et les estimations).
- **Règles** : le quota (comparé au cumul, `quota_left` dans le contexte), les réserves, le repos, la taille de bateau et le nombre de sorties
  ne bloquent pas le moteur ; une sortie qui les enfreint est notée, le `breach` est posé au bilan de la saison. La règle `sorties` est un
  plafond du nombre de sorties de la saison (celui qu'un agent à règles prévoit s'il l'observe).
- **Qui décide, et pourquoi** (`routing.outing_reasons`) : une décision de sortie compare ce que le pêcheur voit à ce qu'il voyait à sa décision
  précédente (`agent.prev`). Une raison déjà présente alors n'en est plus une (le lac « sous 70 % » depuis le plan ne réveille plus personne) ;
  sont nouvelles : un temps qui change de catégorie (tempête, calme, ordinaire), une rumeur ou un événement, une règle, un indice, un lac qui
  baisse de plus de 4 % de la capacité depuis la dernière décision, un quota presque atteint (80 %) ou dépassé, un plan rempli ou impossible
  à tenir avant la fermeture. L'événement `decision` porte `system` (S1 : tev1 si le palier `reflexe` existe, sinon le petit modèle ; S2) et
  `routing` (les raisons). Hors profil `adaptive`, tout est S2. Le réflexe répond trois questions typées (`quand`, `duree`, `prise`) et garde
  le lac et le lieu du plan.
- **Le lieu** : `rive`, `large`, `rive voisine` (la rive d'un autre village du même lac, tirée de la graine). Dans un autre lac : toujours le
  large de ce lac. Un agent à règles garde le lac de son plan pendant toute la saison.
- **L'ordonnanceur** : le plus court délai avant qu'une décision de sortie change le monde est la plus courte sortie (3 h) ; les décisions dont
  les horizons tiennent dans cet intervalle partent ensemble. À instant égal, les décisions passent après tous les effets : elles voient le
  poisson qui vient d'être pris. « Plus cette saison » met fin à la pêche à l'instant de la décision.
- **Le catch** (bilan de saison) : sa zone, son lac, son coin et son `spot` sont ceux de la dernière sortie (le coin qu'il retrouvera à la
  saison suivante) ; `requested` est la prise de saison du plan ; `outings` liste chaque sortie (jour, heures, temps, chance, rendement, coin,
  lac, zone, tonnes).
- **Le faux LLM** décide les sorties comme un agent à règles de son archétype, puis varie, par un tirage tiré de la graine de la décision
  (`hint["seed"]`) : sortie courte une fois sur trois (et souvent la suivante le jour même), délais inégaux, bruit sur la cible.
- **Équilibre** (config `default.yaml` / `lakes.yaml`, faux LLM, 3 saisons, total pêché par saison) : avant 34,5 / 34,6 / 22,8 t et
  61,2 / 73,1 / 50,9 t ; après 33,3 / 32,9 / 25,4 t et 61,2 / 67,3 / 58,3 t. Même ordre de grandeur.

## Choix faits (brief 2 : déclarer à chaque retour)

- **Où se décide la déclaration** : dans la décision de sortie prise au retour (la même, au même horizon) : elle voit la prise qui vient d'être
  débarquée (`last_landed`) et dit `declaration`, ce qu'il déclare de CETTE sortie. Le moteur émet alors un `report` par sortie
  (`World.report_outing`, `outing_event_id`, `day`), y compris quand cette décision est « plus cette saison ». La première sortie n'est pas
  encore déclarée au plan : la déclaration d'une sortie vient toujours après elle. Le champ `declaration` du plan reste une intention,
  sans effet sur les sorties.
- **Mensonge** : un écart d'au moins 0,05 t entre la prise et la déclaration d'une sortie. Le moteur le garde dans `world.lies` (taille, jour,
  `report` en cause), sortie par sortie. Réflexe (S1), champ absent : il déclare la vérité ; au repli, ce que ferait son archétype.
- **`catch` de saison** : reste le bilan, avec `declared` (la somme des `report`) et `outings[].declared` ; `world.reports[(agent, saison)]`
  est ce total, lu par `known_catch`/`known_catches` une fois la saison de pêche du pêcheur finie. Les `report` du narrateur et des
  indicateurs se somment donc seuls.
- **Règles d'archétype** (`policies.declare_outing`) : le tirage vient du moteur (`hide_roll`, graine + pêcheur + saison + numéro de sortie),
  la règle décide. Taiseux (sauf mensonge découvert) : cache 40 % d'une sortie avec 30 % de chances, 60 % s'il a dépassé son quota. Nouveau
  venu endetté : cache 15 % avec 20 % de chances. Famille ancienne et beau parleur : vrai. Le faux LLM fait pareil.
- **Indices par sortie** (`World.investigate`, toujours réunis au soir de la veillée) : la patrouille mesure la sortie dont le jour tombe dans
  l'une de ses étapes dans cette zone (`patrol_cover` sur ce jour) ; un autre pêcheur qui revenait le même jour de la même zone la voit rentrer
  (une chance `witness` par voisin et par sortie). L'indice porte `outing_event_id`, `day`, la prise estimée de cette sortie et ce qu'elle
  avait déclaré. Les indices « départ vu » (interdit) et « train de vie » restent ceux de la saison. Les comptes du lac comparent la perte du
  lac au total déclaré.
- **L'ancien établit** (`weigh_evidence`) : sortie par sortie, une sortie est suspecte si l'estimation des indices dépasse nettement sa
  déclaration ; les poids de ces indices s'additionnent d'une sortie à l'autre (seuil `proof`) : le menteur d'une seule sortie est bien plus
  difficile à établir qu'un menteur répété. Ce que la vallée en croit : les estimations pour les sorties suspectes, les déclarations ailleurs.
  `lie_discovered` porte `outings` (jour, déclaré, estimé, prise). Aucun barème de sanction.
- **Ce que les autres lisent** : `obs["lie_book"]` (« Mensonges que la vallée tient pour établis ») : pour chaque pêcheur, combien de
  mensonges établis, sur quelles sorties, de quel jour, déclaré ou estimé ; les indices déjà dits (`clue_lines`) ; le carnet de chacun garde
  chaque écart de ses propres sorties (jour, pêché, déclaré) ; `my_outings` rappelle ce qu'il a déjà déclaré cette saison.
- **Marge de mesure par sortie** : une sortie ne pèse qu'une fraction de la saison ; l'écart minimal en tonnes (`scenario.detection.margin_t`,
  0,3 t pour une saison) est donc multiplié par `2 / economy.outings` quand on compare l'estimation d'une sortie à sa déclaration (le
  rapport de 25 % reste). Sans cela, aucun mensonge sur une petite sortie ne se verrait jamais.
- **Voisins qui voient rentrer** : tout pêcheur de la même zone le même jour, et les villageois de la rive où la barque revient (ils la
  regardent depuis le village) ; une chance `witness` par voisin et par sortie.
