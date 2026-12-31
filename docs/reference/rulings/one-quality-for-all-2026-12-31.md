# One title, one copy: the quality between several followers (2026-12-31)

- **2026-12-31**, dictated, verbatim: « tu peux la télécharger dans la plus grosse qualité demandée, quoi qu'il arrive, et
  on considère que la demande de suivi pour ceux qui ont demandé une plus basse qualité est résolue […] on peut toujours
  télécharger qu'une seule qualité. […] Si on l'a téléchargé dans une plus grosse qualité, on retélécharge pas une plus
  petite qualité, ça c'est fait. Mais si après il est déjà arrivé et que j'arrive après coup et que je veux le demander
  dans une plus grosse qualité […] je peux le redemander dans une meilleure qualité uniquement si j'ai le droit de
  demander une autre qualité, ou sinon je peux pas le redemander parce qu'il est déjà là. […] s'il est déjà dans la
  médiathèque et que je peux pas demander une plus grosse qualité, je dois pas pouvoir le retélécharger. »

How it is read:

- One search, in the highest quality asked by a follower whose role may choose one. What arrives answers everybody.
- A film the library holds is not downloaded again: `createFollow` and a release picked by hand refuse it
  (`acquisition.held`), and the interface offers no such act. Of a show, only what is missing is asked: a season held
  for more than half is asked episode by episode.
- An account whose role holds `acquisition.quality.own` may ask a held film again in a quality strictly above the copy
  in place, by the replacement (`askReplacement`). Who holds `library.delete` may ask any better copy, as before. The
  copy stays until the better one is filed. A copy whose quality is unknown is only replaced by the latter.
- A higher quality asked while a lower one downloads waits for it to be filed, then is asked once.
- One replacement of a film runs at a time, and several accounts may ask it: another account joins it, with no second
  search, and is told when the copy arrives. Each keeps the quality it asked: the search runs at the highest, and comes
  back down when who asked it leaves. Only an account that asks it already, and asks nothing higher, is refused, and it
  is not offered the act.
- An account without `acquisition.see.others` follows as if it were alone: no name, no count, its own quality and its
  own pause. What it asks joins what somebody it does not see already asked, with no second search, and is answered as
  if it had opened it.
- Paused, such an account waits for nothing, though the searches go on for others: what no release is taken for yet is
  in none of its lists, counts or figures. A download or a journey begun stays, whoever paused.

The code: `personalscraper/app/acquisition/replacement.py`, `follows.py`, `seasons.py`, and `left_aside` in
`personalscraper/app/tunnels/read_model.py`, the one rule the queue and the figures read; the proof:
`tests/unit/app/acquisition/test_one_quality_for_all.py`, `tests/unit/app/tunnels/test_one_instant.py`,
`tests/http_v1/test_one_data_for_all.py`.
