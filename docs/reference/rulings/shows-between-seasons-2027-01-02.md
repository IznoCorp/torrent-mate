# Shows between two seasons (the operator, 2027-01-02)

Replaces « a show merely up to date stays followed » (2026-12-29).

- **Departure.** « À un mois après, on peut retirer une série du suivi si elle n'a pas de nouvel épisode annoncé. » On the proofs an
  ended show leaves on: every aired episode in the library, no open ask, shown by Plex. An episode or a season listed without a date is
  announced. What is not known keeps the follow.
- **One followed for its next season stays.** « Au bout d'un an, je la rajoute, bah là, à ce moment-là, je veux qu'elle reste. » It is the one
  somebody followed after its last episode, with nothing of it left to bring; each follower's own date counts.
- **Return.** A new season is proposed once: followed, or never proposed again (« il faudrait que je le rajoute manuellement »).
- **An announced season comes back a month before it starts**, not at its announcement. « Pour les séries qui doivent revenir en suivi on
  les fait revenir en suivi que 1 mois avant la sortie des épisodes. » A season starting on 9 July is proposed from 9 June. A show still
  followed is not concerned: an announcement keeps it followed.
- **A return is proposed only to the accounts that watch the show**, each by its own viewings on Plex. « On propose la reprise du suivi que si
  les épisodes [ont] été vu[s], donc pas quand "Aucun épisode vu" et on le propose qu'au compte qui ont vu des épisodes. » Episodes marked
  as watched count. Marks that Plex's history has no row of are read for the
  server's owner alone: the server's token is theirs. An account without a Plex link is proposed none.
- **A show that lacks episodes or seasons never asks** because of them, two episodes in one file included: only a season AFTER the last one
  held is new.
- **The rule is a simple one that covers most answers.** « Quelle est la règle la plus "simple" […] qui permet de couvrir le plus grand
  pourcentage de nos réponses ? » Two people answered on the 73 shows concerned: 146 answers, 29 yes. Proposed to an account: a season out
  since six months at most or starting within a month, of a show it saw three episodes of at least, and a tenth of the episodes held
  (`personalscraper/app/acquisition/new_seasons.py`, the four constants). It agrees with 132 of the 146. Of the 29 yes it finds 17; five
  of the others are of shows the account never saw, which the ruling above leaves out. Two no are proposed.
- **It is a proposal, answered in its panel**: « Relancer le suivi » or « Plus tard » (the card comes round again); « Pas intéressé » ends
  it. Shown in « Découvrir », the filter's « Nouvelles saisons ».
- **One that has waited too long is proposed to leave.** « Des séries qui n'auraient pas d'épisodes pendant trop longtemps… seraient aussi
  proposées à sortir du suivi. » Two years with nothing aired nor announced, counted from the later of the last aired episode and the day
  the person followed it: one card in « À traiter », « Garder » or « Ne plus suivre » in its panel, each follower for itself, no
  notification, nothing left by itself. « Garder » holds until a new episode airs (`personalscraper/app/acquisition/long_waits.py`).

## A profile shared by several people

Two people watch together on one Plex profile they share, beside their own: « [nous] avons aussi un compte en commun
[…] peut-être qu'il faudrait prendre ça en compte ».

- An Admin gives an account the shared profiles, none, one or several, on its panel in « Comptes »; one profile may be
  given to several accounts. Only a profile of the owner's Plex Home that is no account's own identity is offered.
- What is watched on it counts as the account's own viewing for the new seasons proposed, the suggestions drawn from
  viewings and the titles seen, here as above.
- It counts for nothing else: who sees what in « Lecture », the remote and the notifications stay on the account's own
  Plex identity (`personalscraper/app/playback/shared.py`).
