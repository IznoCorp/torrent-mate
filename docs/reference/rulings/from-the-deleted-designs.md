# The operator's sentences kept from the designs of merged lots

The designs and plans of the lots that merged are deleted; git holds them at `b657c5957`
(`git show b657c5957:<path>`, the paths below being under `docs/features/`). These are the operator's sentences they
quoted and that no other document holds, as each document quoted them, cuts included. A choice he made by its letter
alone is in `operator-method.md` § 3 or in the other files of this directory.

## Principles and method

- 2026-09-29, « les composants sont réutilisés […] si un jour je change un composant ça change partout »
  (`maquette-desktop/DESIGN.md` § 0).
- « trop de gates, trop de harnais, trop de sécurité » (`maquette-conformity/plan/INDEX.md`).
- 2026-10-01, « on peut préparer déjà certains briques, SSO Plex, FCM, nouveaux tracker à ajouter, ... tout ce qui sera
  néccéssaire à la refonte et ne sera pas affecté par mes changements/adaptations/ajouts sur le design. »
  (`backend-bricks/plex-sso/DESIGN.md` § 0).
- The order in which the harness was to be shared by the open work: « #636 keychain → #635 → conformity train (tabs
  first, then the 369 px width red rule) → catalogue 76 → L16-bis code → L17 » (`maquette-l16bis/DESIGN.md`,
  DECIDED 7).

## Navigation

- 2026-09-29 17:07, « … quand je fais Systèmes => Réglage et que je reviens en arrière … je reviens pas sur la page
  précédente mais à la racine sur Acquisions. C'est une violation du système de routing demandé. Vérifier les autres
  cas également » (`maquette-navigation/DESIGN.md`, contract). Every back returns to the page one came from
  (constitution § 16).
- 2026-08-30, Q1, kept in English only: « the drawer alone, at every width — and not frozen […] a rail is drawn only if
  real use asks for it » (`maquette-desktop/DESIGN.md` § 0). Amended on 2026-10-01: from ≈ 1 024 px the drawer is pinned
  open (`operator-method.md` § 3).

## Acquisition

- 2026-09-29 17:36, « Lors d'une récupération d'une saison entière sur une série suivit, on doit pouvoir voir qu'une
  récupération de saison à été lancé et est en cours, et on doit s'assuré qu'aucun téléchargement d'épisode de la
  saison se lance en parallèle » (`maquette-season-recovery/DESIGN.md`, contract).

## Accounts, roles and rights

- Ruling 20, « Si je veux donner des droits particuliers à un utilisateur je lui crée un rôle particulier »
  (`maquette-l18/DESIGN.md` § 0.1); « Comptes gère les rôles (leurs droits) et l'attribution d'un rôle à chaque compte »
  (`maquette-l18/plan/phase-27-comptes-contract-roles.md`); of the role a profile shows, « il ne ment jamais »
  (`maquette-l18/DESIGN.md` § 2.2).
- Ruling 21, round 9 question 13, 2026-09-27, « les noms des rôles et la répartition des droits entre eux sont du
  PARAMÉTRAGE (page Comptes), pas du dessin ; le dessin fixe seulement la LISTE des droits… [et] les rôles fournis comme
  valeurs de départ » (`maquette-l23/DESIGN.md` § 0.2).
- Ruling 23, « le plafond d'instance de L18 devient une liste d'écritures interdites par instance »
  (`maquette-l18/plan/phase-20-per-instance-seeds-and-the-reason.md`).
- Round 9 question 14, on what a manager who is not Admin may assign: « si on peut faire A simplement je préfère,
  sinon B … condition : le dessin de L18 le mesure à une phase au plus (≤ 15 points) ; au-delà, B sans nouvelle
  question. » (`maquette-l18/plan/phase-31-comptes-assigning-a-role.md`). A was measured feasible and drawn: such a
  manager creates, renames or assigns only a role within their own rights.
- Round 10 question 6, « l'accès aux réglages de qualité est un droit tout de même […] Même lecture pour la pause :
  c'est un droit, et « tous » s'entend de tous les demandeurs qui l'ont »
  (`maquette-l18/plan/phase-16-the-pause-of-an-acquisition.md`).
- On the bottom bar, « 2 à 4 boutons » (`maquette-l18/DESIGN.md` § 3.2). A role that opens one page has no bar.

## Trackers and cross-seed

- 2026-09-29 16:58, on the trackers, « le but est d'en ajouter … notamment v3x.club et draupnirr.xyz, mais aussi
  digitalcore.club » (`backend-bricks/trackers-t1/DESIGN.md` § 0).
- 2026-09-29, a defect he read on the Trackers page, « l'onglet Tracker est en premier »
  (`maquette-l16bis/DESIGN.md` § 0.1): the page opens on « Torrents ».
- 2026-09-27, on the cross-seed switches found off, « les « non » … sont des valeurs d'exemple jamais touchées, pas son
  choix » (`maquette-l17/DESIGN.md` § 2.2).
- 2026-09-27, round 8, the open questions of the cross-seed (`maquette-l17/DESIGN.md` § 7.2):
  1. B, « le bloc « cross-seed » de la fiche média, réservé à l'administrateur, attend L18 et son modèle de droits ; L17
     dessine le reste ».
  2. A, « l'interrupteur de cross-seed d'un tracker se manœuvre aussi depuis la page Trackers … par la même écriture de
     configuration que Réglages ; une seule écriture, deux portes. »
  3. A, « « Chercher un partage croisé » par torrent — une recherche bornée par les limites du moteur (quota quotidien,
     délai) … une opération demandée au back-end. »
  4. A, « pas de fil des injections et des refus ; chaque ligne montre son dernier état … l'historique de Système reste
     la seule trace du passé. »
  5. A, « un cinquième mot d'état, « sans correspondance » … chaque torrent cherché a sa ligne. »
  6. B, « « stoppé » = un cross-seed tournait et a été arrêté … avec sa date ; « tracker sans cross-seed » = aucun n'a
     jamais tourné et aucun ne peut. »
  7. A, « quand l'interrupteur général du cross-seed est coupé, la ligne de chaque tracker et la section disent « le
     moteur est coupé » … chaque tracker montre cette cause plutôt que la sienne. » Corrected at the coherence round
     (M6, `coherence-2026-09-27.md`): the tracker's own cause is said too.
  8. A, « le badge de Trackers compte les ÉCHECS de cross-seed seulement … et un échec d'UPLOAD … comptera comme un
     échec. »
- 2026-09-27, round 9 question 5, the option of the confirmation that switches a tracker's cross-seed off, unchecked by
  default: « couper aussi les cross-seeds en cours pour ce tracker » (`maquette-l17/DESIGN.md` § 3.2).
- Round 8 question 18, on the upload of a torrent, « le § 19 de la constitution recevra une phrase, de sa main »
  (`maquette-l23/DESIGN.md`).

## Système

- The runs list, « tableau coupé sur la droite » (`maquette-conformity/plan/phase-05-system.md`, B-576): the list is
  readable whole at a phone's width.
