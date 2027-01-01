# A season with no pack goes by its episodes at once (2027-01-01)

- **2027-01-01, 21:00 Paris**, asked again once a season of the preprod waited with nothing to tap, verbatim: « A : Oui,
  tout de suite, dès la recherche qui n'a pas trouvé la saison. Personne n'attend ; en contrepartie, une saison entière
  publiée le lendemain arrive trop tard, et plusieurs petits torrents sont à garder en partage. Petite modification. »

How it is read:

- A season's search that concludes without a pack to take splits the request: each missing episode gets its own row and
  is searched in the same pass. A pack nobody shares is no pack to take.
- An outage or a refused key concludes nothing: the season is searched again, whole. So is a season whose releases wait
  for a person's pick, or whose missing episodes the library cannot name.

## The answer it replaces

- **2027-01-01, 12:18 Paris**, asked what the application does when a person touches « Récupérer la saison » and only
  separate episodes exist, verbatim: « A : Le dire et proposer : la carte affiche « Pas de saison complète, 6 épisodes
  trouvés séparément » avec un bouton « Prendre les épisodes ». Rien ne part sans ce geste, sinon l'attente de 30 jours
  continue. Petit changement de l'écran et du serveur. »

How it is read:

- The episodes proposed are those the season's own search read and the one selection of an episode would take (profile,
  language, ceilings, freeleech). No tracker is asked again.
- « Prendre les épisodes » (`takeSeasonEpisodes`) turns the request into its episodes: those found are taken, the others
  are searched one by one, and the engine never asks that season whole again.
- Without the gesture the season waited for a pack, and went by episodes at the cadence's cutoff (30 days), a date the
  screens say.
- A season's request always leaves a way out: « Abandonner la demande » for a one-off, « Ne plus attendre cette saison »
  on a followed show.
