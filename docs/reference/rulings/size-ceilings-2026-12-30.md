# An episode, a film and a season each have a maximum size (2026-12-30)

- **2026-12-30, 18:37 Paris**, verbatim: « 3Go un épisode, 15Go un film et 50Go un saison, c'est les valeurs max on les
  redéfini pour ces 3 catégories (et on les appliques sur tout les environnements (dev, staging et prod quand on aura
  déployé en prod) On privilégie toujours les releases les plus légère pour la même qualité, et on respecte toujours le
  profil qualité ».

How it is read:

- « Go » is decimal: 3 is 3 000 000 000 bytes. The three values are the code's defaults, so every environment has them;
  each stays editable in the settings. The former single ceiling, `acquire.max_release_size_gb`, is read no more.
- What is **asked** picks the ceiling, and the whole torrent is weighed, since every file of it is downloaded. A film
  offered in a collection weighs the collection.
- A double or a triple episode is one piece of work: a release whose name spells two or three episodes may weigh 3 for
  each, 9 at most. A name that lists more than three is a pack, held to 3 in all, like a name that does not spell them.
- A pack of several seasons, or a whole show, is never taken for one season, and a season's pack never for one episode:
  no part of a torrent is downloaded alone, and the weight of one season in it is not known.
- A size the tracker does not state is refused.
- A ceiling only refuses. What the quality profile refuses stays refused, however light.
- A season that falls back to its episodes after thirty days still does; each episode is then under 3.

The rule: [`CONFIGURATION.md`](../CONFIGURATION.md) `acquire.max_episode_size_gb`; the code:
`personalscraper/acquire/cost_limits.py`.
