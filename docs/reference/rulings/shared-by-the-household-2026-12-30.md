# What the household shares: one follow for several, one treatment for all (2026-12-30)

- **2026-12-30, 22:00 Paris**, verbatim: « Un suivi devrait pouvoir être suivi par plusieurs personnes, même si une série
  est déjà en suivi. Par exemple, là, The Beer est suivi par [un autre compte du foyer]. Moi, je devrais pouvoir la suivre, parce que comme ça,
  si [cette personne], elle décide de la mettre en pause, mais que moi, je l'ai pas mis en pause, alors du coup, ça continue. Tant
  que tout le monde l'a pas mis, tous ceux qui la suivent n'ont pas mis en pause. »
- **2026-12-30, 22:17 Paris**, verbatim: « comment c'est possible que un utilisateur membre de la famille puisse voir des
  choses que l'admin ne voit pas. »
- **2026-12-30, 22:19 Paris**, verbatim: « des choses qui ont été traitées par quelqu'un doivent plus être traitables par
  d'autres. Si moi je les marque comme vu, ça doit être marqué vu pour tout le monde, non? »

How it is read:

- Anyone may join a follow another account made. There is one follow, with several followers: joining asks again for
  nothing that is on its way, held or set aside.
- A follow pauses once every follower paused it. Whoever pauses alone stops nothing for the others, and is told so.
  Whoever leaves takes only themselves off.
- What an act settles is settled for everybody: a closed journey marked seen, a decision, a block answered, a release
  chosen. It leaves every account's list at once; whoever did it, and when, stays to be read in the journey.
- An act is offered to whom it concerns: who asked for the medium, and who pilots every acquisition. An account that
  only reads the others' acquisitions settles nothing of theirs.
- What a member of the household reads, the Admin reads too, in every read of the contract.
- What is personal stays each account's: whether it read a notice, the suggestions it rejected, its own quality floor
  and its own pause, its sessions, its devices and its follow rules.

The code: `personalscraper/app/acquisition/model.py` (`in_force`), `personalscraper/app/tunnels/service.py`
(`dismiss_closure`); the proof: `tests/http_v1/test_one_data_for_all.py`.
