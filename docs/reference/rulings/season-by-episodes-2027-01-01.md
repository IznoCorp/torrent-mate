# A season with no pack: its episodes are proposed, never taken unasked (2027-01-01)

- **2027-01-01, 12:18 Paris**, asked what the application does when a person touches « Récupérer la saison » and only
  separate episodes exist, verbatim: « A : Le dire et proposer : la carte affiche « Pas de saison complète, 6 épisodes
  trouvés séparément » avec un bouton « Prendre les épisodes ». Rien ne part sans ce geste, sinon l'attente de 30 jours
  continue. Petit changement de l'écran et du serveur. »

How it is read:

- The episodes proposed are those the season's own search read and the one selection of an episode would take (profile,
  language, ceilings, freeleech). No tracker is asked again.
- « Prendre les épisodes » (`takeSeasonEpisodes`) turns the request into its episodes: those found are taken, the others
  are searched one by one, and the engine never asks that season whole again.
- Without the gesture the season waits for a pack, and goes by episodes at the cadence's cutoff (30 days), a date the
  screens say.
- A season's request always leaves a way out: « Abandonner la demande » for a one-off, « Ne plus attendre cette saison »
  on a followed show.
