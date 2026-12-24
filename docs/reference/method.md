# TorrentMate — what is particular to this project

The generic method lives in the skills: `implement:*` (feature → phase → check → close, and the
pull request), `orchestrator:*` (dispatching agents), `pr-review-toolkit:review-pr` (the lot's
reading), `github:*`. This page holds only what is TorrentMate's, and it is the whole of the
project's method. A finding of an audit, a reading or a bug is fixed in the product, not made a
rule. The aim, in his words: « Seul 35 % du temps produit le code. C'est inacceptable ! »
— « Alléger les gardes et faire avancer le dev. » — « Il faut arrêter de chercher la perfection, et
chercher l'efficacité. »

## Authority — his words

- `docs/reference/product-intent.md` (constitution), `operator-method.md` § 1 (principles) and
  § 3 (decisions), the lots' `DESIGN.md`: his, amended by him alone. A web PR cites the §§ it serves.
- The maquette (`webui/design/`) is the v1 frontend, developed together with its backend
  (product-intent § 15); what is in it is validated, the existing is the reference, new work conforms
  to it.
- He decides the functional; everything else goes on without him: decide, merge, deploy `develop` to `main`.
  `staging` follows `develop` at each green `develop`, without his word (his 2026-12-23: « Donne moi la manip à faire pour que ça ne bloque plus jamais, on ajoute une permission définitive, tu dois être autonome là dessus ! » and
  « Tu corrige tout par la voie la plus rapide possible et tu arrête de me demandé mon mot pour déployer ! »). Deploying to `prod`, the switchover, stays his: it moves on his word only. His
  feedback corrects what was expected; it enters the lot in flight, whichever lot caused it.

## Lots here

- Order and done-when: the frontend's in `docs/reference/frontend-architecture.md` § 4, the backend's
  (K0–K9) in `docs/reference/backend-brief.md` § 6. Where it stands, front AND back: `IMPLEMENTATION.md`,
  rewritten by the orchestrator at each deployment of `develop` to `main`, not at each PR (a file every PR touched
  would conflict them all); no CI check holds it. A phase is one surface. `CLAUDE.md` names the two
  gates the skills run.
- Push at every commit: tm-design shows him the work in flight (`develop` plus the lot), and he
  accepts its false bugs.
- A lot's PRs target `develop` and merge as soon as their CI is green — that is what puts them on
  tm-design. `main` and `staging` then follow each green `develop` (« The flow's scripts ») and wait
  for no lot. A lot is done when its gates are green and ONE independent reader has looked at the
  lot's screens at 390 px on tm-design, in one round, every major fixed: that reading closes the
  lot's rows, it moves no branch. His own trial
  may come long after; what it finds is noted and fixed in whichever lot is in flight.

## The flow's scripts

`feature → develop → main → staging → prod` (`docs/features/git-flow/DESIGN.md`). Every step run by
hand is a plain script any session runs — the orchestrator or any agent — from any clone, with `gh`
signed in (his 10-01: « des scripts à lancer au besoin que l'orchestrateur ou tout autre agent peut
également appelé »). Each refuses with one line saying why, pushes nothing with `--dry-run`, and never
forces.

| Step | Invocation | Who, when |
| --- | --- | --- |
| Deploy `develop` to `main` | `scripts/promote.sh main [<sha>]` — `develop` → `main`; refused unless `develop`'s CI push run at the sha passed the whole suite (every `test-shard` and `test`; the run is printed), and every commit is a merged PR into `develop` whose required checks were green (a PR listed with its reason in `scripts/promote-exemptions.txt` skips that test and is printed at each deployment; an entry is added by a PR) | any session, at each green `develop`, before deploying the preprod |
| Deploy the preprod | `scripts/promote.sh staging [<sha>]` — `main` → `staging`; the poller deploys it within 60 s (`tm-staging`'s `/api/v1/health` → `buildCommit` `staging @ <sha>`) | any session, at each green `develop`, right after `promote.sh main` at the same sha, without his word |
| Deploy production | `scripts/promote.sh prod [<sha>]` — `staging` → `prod`, then the tag `v<__version__>`; refused if that tag exists | any session, on his word only (« mets en prod ») |
| Raise the version | `scripts/promote.sh release` — when `develop`'s version is already tagged, opens the one PR into `develop` that raises it a patch (armed); otherwise says there is nothing to raise | before `promote.sh prod`, when it refuses a version already released |
| Tag a hotfix | `scripts/promote.sh tag` — tags `prod`'s tip after a hotfix PR merged into `prod` | whoever merged the hotfix |
| Merge a hotfix back | `scripts/promote.sh backport <c>` — `prod`'s tip merged with `develop` on `backport/<c>`, the `__version__` conflict resolved to `develop`'s, unchanged (the next release raises it) (any other conflict: it stops, pushes nothing, names the file), its PR into `develop` armed with the MERGE method | whoever merged the hotfix |

`<sha>` defaults to the source branch's tip; `--dry-run` goes anywhere on the line. A hotfix:
`git switch -c hotfix/<c> origin/prod`, the fix with its regression test, `__version__` = prod's plus
`.1`, a PR into `prod` (squash, auto-merge), then `tag` and `backport <c>`. Until the backport merges,
`promote.sh prod` refuses (not a fast-forward) — by design.

Before arming a PR: `git merge-tree --write-tree origin/develop <branch>`. Clean ⇒ arm the verified
head as it is, no rebase; a conflict ⇒ merge `develop` in. A stacked branch whose base was
squash-merged keeps its `rebase --onto`.

## Gates

| Gate | What | Time |
| --- | --- | --- |
| Phase | `make lint` · maquette `npm run typecheck && npm test` · pytest of the touched modules | 1–2 min |
| Push (hook) | ruff, mypy | < 1 min |
| Lot close | `make check`: lint, the cheap guards, frontend (typecheck, eslint, vitest, build, OpenAPI and contract-type drift) | ~2 min |
| CI | lint, mypy, pytest, guards + no-French, frontend, pip-audit, licenses, gitleaks; on a pull request touching the maquette, every harness rule in four shards; all of it again on `develop` after every merge | 1–20 min |

A pull request runs only the Python tests in relation with its diff, plus the cheap pins
(`scripts/choose-tests.py`; the map: `docs/reference/testing.md` « CI: the related tests »); an
unknown, deleted or file-destroying path runs the whole suite. The label `full-suite` forces the
whole suite on a pull request; a pull request into `prod` (a hotfix) always runs it. Every push to
`develop` runs the whole suite in four shards balanced on measured times. `promote.sh main`,
`staging` and `prod` refuse a sha whose `develop` push run did not plan and pass the whole suite
(every shard, `test`, and the run itself, its coverage threshold included), and print the run they
read: the first deployable commit is the squash of the pull request that brought the gate
(torrent-mate#1451); an older one has no shard to show. The way back to the previous version
(`docs/reference/operations.md` « The way back ») moves no branch and never runs `promote.sh`, so
the gate does not stand in its way.

The pytest and the harness run on GitHub, not on the machine that also serves production. A
rule broken by an intended change is updated or deleted in the same lot. A new rule, guard or check
comes only from a defect that reached him or the product; rigour comes back when one shows it (09-12).

## Bugs

- Every defect he or a tester (TM Bugs) reports is a row in `BUGS.md` the same day, with their words and its
  dispatch row. Its fix carries a regression test seen red and repairs the family (09-28): the cause is fixed, no instrument is built for it.
- At each deployment of `develop` to `main` the orchestrator rewrites `IMPLEMENTATION.md` and re-reads the whole `BUGS.md`
  table against `dispatch-record.sh summary --open` (`BUGS.md` rule 6 gives the three figures and the rows left
  out of the count).
- The review archive (`~/dev/review-archive`, a private git repository): at each lot close and each
  deployment of `develop` to `main` the orchestrator commits and pushes it, and `git -C ~/dev/review-archive status --short | wc -l`
  reads 0 after it. A file its `.gitignore` keeps out is never force-added.

## Code

- Durable text in English; only his two documents are French. UI copy in
  `webui/design/src/i18n/fr.json`, never in code; names in English (checked in CI).
- No backward compatibility (09-29). A route change ⇒ `make openapi`, commit the generated files.
- Conventional Commits, no version prefix, no AI attribution (`hooks/commit-msg`). A PR leaves
  `__version__` alone; the version rises once per release (`scripts/promote.sh release`).
- No date or hour is written from memory: briefs and memories are named by their subject,
  state-journal lines carry no hour, a dispatch record's `opened` is left to its script; git and
  file times give the rest.

## The machine

- Every `rg` has `--type py` or a `-g` glob (a 14 GB fixture). Heavy local runs go through
  `scripts/heavy.sh`, which admits them by budget: 8 cores, minus the reserves of what serves
  someone (Plex per session, Parsec while connected, qBittorrent while downloading, macOS), minus
  the runs already admitted, each class at its declared cost; `--budget` prints it. Plex is
  followed on its own signal, not a calibrated share (10-01): a direct play holds 0.3 core, a
  transcode 1 at its start; while a transcode that is not throttled runs under speed 1.5 no run is
  admitted, and under 1.1 the most recent run heavy.sh admitted is stopped (SIGSTOP) until the
  speed is back above 1.5, then continued. Tools default to half the processors. Kill what you start (his 09-02: « Toujours nettoyer […] TOUT ! »).
- The queue is first-in first-out, save for a head held off for a reason of its own (12-24): it
  says so in a marker, `held/<ticket>` under `HEAVY_HOME`, and a later demand passes it for two
  reasons only. The served copy (`browser`, `rule`): a `test` or a `build` passes, never a
  `browser` or a `rule`; no bound, since a test never takes the copy and the head's reason changes
  the moment the copy is free. Memory: a demand with a strictly lower floor passes, for
  `HEAVY_PASS_SECONDS` (900) from the head's first refusal for memory, a clock no change of reason
  resets, then the head holds a reservation and nothing behind it is admitted until it is in. Plex,
  the budget, the idle cores, the pressure and the load stay strictly first-in first-out. A dead holder's marker falls like a dead ticket.
- Building agents have no fixed ceiling (10-01): one more only while `memory_pressure` is normal,
  its heavy runs waiting their turn in `heavy.sh`'s budget.
- Never a server on 8710/8711; never qBittorrent's localhost bypass; `personalscraper run` in the
  foreground. The machine reboots every Monday at 05:00.
