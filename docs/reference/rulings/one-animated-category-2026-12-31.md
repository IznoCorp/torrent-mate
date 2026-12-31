# Anime and animated series are one (2026-12-31)

- **2026-12-31, 14:40**, verbatim: « Attend pour moi animes et series animés c'est la même chose je fais pas de
  distinctions ! y'a pas de dossier dédié à l'un ou à l'autre ! »

How it is read:

- The reader is offered one name and one lens: the category ids `tv_shows_animation` and `anime` are named alike, the
  library's « anime » lens is part of « Animation » (an address naming it lands there), and a settings picker offers
  `anime` only while it is the value held.
- A new animated series, Japanese or not, takes `tv_shows_animation`: that is what `config.example/` and the defaults
  say for `anime_rule.maps_to` and for TVDB's genre 27. An installed overlay says it in its own two lines.
- Nothing held moves. `anime` stays a declared category, since folders on disk carry it: a show held there keeps its
  folder, its new episodes are merged there, and the index keeps the category of the folder.
- `library-recategorize` lists no show for being in one of the two rather than the other; a cartoon misfiled elsewhere
  goes to `tv_shows_animation`. No country is asked to tell an anime from a cartoon.
- Films are not concerned.

The code: `one_category` in `personalscraper/conf/ids.py`, `webui/design/src/lib/animated-series.ts`; the proof:
`tests/integration/test_recategorize_cli.py`, `tests/integration/test_dispatch_merge.py`,
`webui/design/src/features/library/one-animated.test.ts`.
