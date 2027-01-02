# « Lecture »: what Plex plays, its history, and the remote control (2027-01-01)

- **Who sees whom**, about 16:15 Paris, verbatim, replacing an answer given minutes before: « que ça soit en cours ou
  l'historique, les infos de qui lit quoi (donc lecture) sur Plex ne doivent être accéssible que sous droit et son
  réservé à l'admin uniquement (pas aux comptes familiale), seul la gestion du player (lancé un truc à distance) doit
  être accéssible par défaut aux comptes familiale. Donc ils verront l'entrée lecture que pour accéder a la future
  télécommande Plex ».
- **The entries**, about 16:10: « pour les entrées (menu bas) on remplace Trackers par Lecture »; the side menu takes the
  same order, Trackers last.
- **The page**, about 16:25: « ok les captures de Lecture sont validées, go (et reservé à l'admin, sous droits uniquement
  pour l'admin par défaut !) ».
- **The remote's drawing**, 17:01: « mes choix sont 1A, 2B et 3A (avec légérement moins d'info sur le bouton pour qu'il
  soit moins chargé) »: the next episodes above the buttons, five buttons on one line, one tap on the usual television
  with an arrow to change it.
- **The phone's dead zone**, 16:55: « le choix du lecteur à l'endroit où on à souvent les caméra sur les téléphone moderne
  donc c'est une zone un peu morte. Le placement est donc mal choisi ».
- **No waiting**, 17:15: « Télécommande, on attend pas la sortie de Plex 2027.0, on lance maintenant ! On
  rectifiera/améméliorera en cas d'observation différente à la sortie de Plex 2027.0 ! »
- **Every television**, just after: « la télécommande doit rester compatible android tv, autre box et autres
  téléviseurs, ... »: a device is what it announces, and nothing is written for one brand alone.

How it is read:

- `playback.view` (now, history, who has seen a medium) is the Admin's by default; `playback.command` (the remote) is the
  household's and the Admin's, never a guest's. Who holds neither has no entry, and the remote names nobody.
- The profile open on the television is the account that counts. Another person's playback is stopped by the Admin alone.
- The remote is on without waiting for the Plex version that takes commands again; what it does otherwise than documented is
  corrected then. Until a television takes commands, the page says why.
- In the remote, an episode's triangle starts it, as on the validated drawing: it is a player's own list. On a show's
  sheet no row bears an act (`docs/reference/interface-behaviours.md`): a held episode's row opens the bottom panel, where
  « Lire sur … » stands, for who holds `playback.command`. The seasons are the one pill of every list.
- On a phone, nothing used often stands at the top centre of a screen; it goes under the thumb, inside the safe areas.

- **No case of its own for a brand, a model or a version** (2027-01-02): « c'est une fonctionnalité générique […] l'app est utilisé en dehors de ce
  foyer, et est générique. » What Plex does not announce is not shown, and nothing explains its absence. Replaces the state « too old ».
- **Who may not see viewings sees the remote and nothing else** (2027-01-02): « ni ce que voit les autres en live, ni l'historique des autres, ni
  même leur propre historique. On ne montre pas qu'il y [a] enregistrement de leur historique de lecture ! » A suggestion drawn from their
  viewings reads « Pourrait vous plaire » to them, and no list explains itself by what was watched.
- **The remote says where players are looked for** (2027-01-02), in a small note under it: the Plex server's local network, and none elsewhere can
  be commanded. It is there as soon as the remote is on, a player found or not.
