# The lightest release of one quality, a 5.1 before a stereo (2026-12-30)

- **2026-12-30, 18:37 Paris**, with the three maximum sizes ([`size-ceilings-2026-12-30.md`](size-ceilings-2026-12-30.md)),
  verbatim: « On privilégie toujours les releases les plus légère pour la même qualité, et on respecte toujours le
  profil qualité ».
- **2026-12-30, 18:41 Paris**, asked « À image et langue égales, l'application doit-elle préférer une version 5.1 à une
  version stéréo plus légère ? », verbatim: « A : Oui, la 5.1 est une meilleure qualité : elle passe devant, et la plus
  légère est choisie parmi les 5.1. Gain : un son complet sur une barre de son ou un home cinéma. Coût : quelques
  centaines de Mo de plus par film. Une version stéréo reste prise s'il n'y a rien d'autre. »
- **2026-12-30, 19:54 Paris**, asked « À résolution égale, une version HDLight compte-t-elle comme la même qualité qu'une
  version normale ? », verbatim: « A : Oui, la même qualité : la plus légère gagne, donc le plus souvent la HDLight.
  Gain : 3 à 6 fois moins de ratio et de place, dans les poids que vous avez déjà. Coût : une image un peu moins fine sur
  grand écran. »
- **2026-12-30, 23:07 Paris**, asked « Parmi les 5.1 : la plus légère, ou le meilleur son ? », verbatim: « A : Oui, la
  plus légère des 5.1, quel que soit le format. Gain : beaucoup moins de ratio et de place, comme « L'Odyssée » à 3,1 Go
  au lieu de 13,3. Coût : le plus souvent un son 5.1 compressé au lieu d'un son sans perte. »

How it is read (what it says of codec, container and source is completed by
[`same-quality-any-codec-2027-01-01.md`](same-quality-any-codec-2027-01-01.md): they part no two qualities any more):

- HDLight and 4KLight are no quality of their own: such a release stands with those of the same resolution, codec,
  container and source, and the lightest of them goes first.
- The size gives no point. A `size` criterion an older `ranking.json5` still holds is left out when the file is read.
- Releases stand together when they have the same picture (resolution, codec, container, source), the same language and
  the same freeleech state: a free one costs no ratio, and keeps its bonus. A group stands at the score, seeders and
  tracker counted, of its release of the best codec, the lightest of those. The release taken is then of the picture his
  ranking puts first, and never heavier than that one.
- Inside a group, in this order: a release that states more than two channels, then every other, one that states a
  stereo and one that states no channels alike; the lightest, whatever its audio codec; at one weight, his ranking,
  where the seeders and the tracker count.
- His points for the audio codecs still help place a group among the others: a codec his ranking does not name has those
  of the nearest one it names (`_AUDIO_KIN`: an E-AC3, an AAC or an Opus those of the AC3, a FLAC or a PCM those of the
  DTS-HD); one near none, and a name that states no sound, have none.
- A 5.1 goes before a stereo of the same picture and language even where the two differ by their freeleech state: a
  freeleech or silverleech bonus of the ranking lifts no stereo over a 5.1.
- With `acquire.prefer_low_ratio_cost` on, releases of one quality go freeleech first, then the lightest; a tracker's
  comfort decides only between releases of one weight and copies of one release.
- A 7.1 is no better than a 5.1. A name that states no channels proves nothing better than a stereo and is one
  quality with it (a 4.65 GB one went before a stereo of 1.30 GB). Nothing is refused.
- A size the tracker does not state is never a light one: it comes after the known ones.
- Two trackers' copies of ONE release have the same size: his ranking picks the tracker, as before.
- The rule chooses among what a search found. It never replaces a copy held by a lighter one of the same quality, and
  deletes nothing: `library-keep-best-copy` keeps both copies when the lesser one, or one of its episodes, is the
  heavier, or when their size alone tells them apart.
- What refuses still refuses, before: the quality profile, the minimum of seeders, the maximum sizes, a film, an episode
  or a season's pack too light for its length, which would else be the lightest and go first.
- A download that never starts is replaced by the lightest of the releases left.

The code: `personalscraper/api/tracker/_ranking.py` (`_lightest_first`, `_sound_place`) and
`personalscraper/acquire/show_length.py`.
