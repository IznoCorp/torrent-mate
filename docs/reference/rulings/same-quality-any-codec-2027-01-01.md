# Any video codec and any source are one quality (2027-01-01)

- **2027-01-01, 12:20 Paris**, asked « À résolution, langue et type de son égaux, faut-il considérer deux versions comme
  la même qualité quel que soit leur format vidéo ou leur source, et donc prendre la plus légère ? », verbatim: « A :
  Oui, la même qualité : la plus légère gagne. Beaucoup moins de ratio et de place. Une version anormalement légère pour
  sa durée resterait écartée. Risque : parfois une image un peu moins fine. »

It completes [`lightest-same-quality-2026-12-30.md`](lightest-same-quality-2026-12-30.md): the video codec, the
container and the source part no two qualities any more.

How it is read:

- A quality is a resolution, a language, a sound (5.1, or stereo and not stated) and a freeleech state. Within one, the
  lightest is taken, whatever its codec, container, source or audio codec; at one weight the ranking decides.
- Which quality goes before which is said by the points of the resolution, of the language and of the freeleech bonus
  alone. The codec, format, source, audio, seeders and tracker criteria act at one weight, between two qualities of
  equal points, and between the copies of one release.
- Two language marks the ranking scores alike are one language (« MULTi.VFF », « MULTi.VFi », a plain « MULTi » with
  the preprod's ranking). Marks it scores apart stay apart (a « MULTi » of Quebec's dubbing alone, « VFF », « FRENCH »).
  A subtitled release is never one with a French one.
- A person calls these another quality, so they stand apart: a high dynamic range (HDR, HDR10, HDR10+, HLG), a Dolby
  Vision with no HDR beside it, and a stereoscopic 3D where the profile keeps it. The ranking says which goes first.
  A cinema recording (CAM, TS) is refused for everyone, as before.
- No container is read in a release's name: « .mkv » at the end of a few names was worth points the others had not.
  The `format` criterion acts on library files alone.
- What one title puts first (a source or a codec) still goes first for that title.
- A release too light for its length is left to a person. A film's floor is 500 kb/s in 720p, 800 in 1080p and 2 100
  in 2160p (H.264 a quarter more, an unstated codec a half more, AV1 and VP9 a quarter less); an episode's stays
  400, 600 and 1 800.
- A replacement still asks a better resolution or source than the copy in place, and `library-keep-best-copy` still
  scores the codec: neither reads this quality.

The code: `personalscraper/api/tracker/_ranking.py` (`_picture`, `_lightest_first`, `quality_of`) and
`personalscraper/acquire/_filters.py` (`undersized`).
