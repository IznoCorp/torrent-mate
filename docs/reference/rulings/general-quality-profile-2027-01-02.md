# One general quality profile for the whole application (2027-01-02)

- **2027-01-02, 12:45 Paris**, verbatim: « Il y a un problème avec le profil qualité par défaut. […] sur la staging, le
  profil qualité par défaut est réglé pour accepter n'importe quelle qualité d'image. […] On a un profil qualité défini
  sur tous les points pour toute l'app. Et ceux qui ont le droit, ils peuvent le redéfinir, le surcharger, suivi par
  suivi. […] par défaut, c'est 1080p ou mieux […] les valeurs par défaut qui doivent être enregistrées pour le profil
  qualité des apps, que ce soit dev, staging et prod quand on passera en prod. […] quand on le règle suivi par suivi, on
  le règle que pour le suivi sur lequel on a cliqué. Pour régler le profil qualité global, il faut aller dans les
  réglages. Et ça, il n'y a que l'admin ou les personnes ayant le droit de le faire […] la source, on accepte par défaut
  n'importe quel type de source. Le codec vidéo, on accepte par défaut H265, H264. On va pas accepter AV1 pour
  l'instant. Avec une préférence H265. Pour la source, on va prendre pas de préférence, donc comme le classement. »
- **2027-01-02, 13:35 Paris**, asked whether the library should renew itself to fit the profile, verbatim: « Non le profil
  qualité c'est seulement pour les suivis et les acquisitions, ce qui est déjà en médiathèque ça ne s'applique pas on garde
  le format (qualité, taille) qu'on a. »

How it is read:

- What the library holds keeps its quality and its size. Nothing asks for it again nor replaces it by itself: a replacement
  is a person's own act (torrent-mate#194, closed).

- The general profile is in the configuration, and its defaults are the code's, so every environment has them:
  `acquire.min_resolution` `1080p`, `accepted_sources` all five, `accepted_codecs` H.265 and H.264, `preferred_source`
  `ranking`, `preferred_codec` H.265, beside `accepted_audio`. It is read again without a restart.
- It is edited in the settings, by who may edit the configuration. Whoever may ask for a medium reads it.
- Each acquisition starts from it and changes it for itself alone. A part a follow left is the general one's, its later
  edits included.
- The general profile refuses only what a release's name states otherwise: a name that states no source or no codec is
  taken. A list a follow chose itself refuses it. A list naming every value refuses nothing.
- A follow with no floor follows the general one. It may choose « any », which takes every resolution, or 720p, under the
  general one. Among several followers the highest applies, and one who chose none counts for the general profile's.
- Production gets it with v1; its v0 configuration is not touched.

The rule: [`CONFIGURATION.md`](../CONFIGURATION.md) `acquire.min_resolution`; the code:
`personalscraper/acquire/general_profile.py`.
