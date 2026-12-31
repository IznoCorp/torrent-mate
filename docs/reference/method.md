# TorrentMate — how the work is done

This page is the whole of the project's method. It was rewritten on 2026-12-25, when the operator
ended the orchestrator-and-auditor method that had run the build until then: « Ne garde pas les
plans et la méthodologie de tes prédécesseurs. […] elle a produit plus de mal que de bien. Tu dois
avoir ta propre analyse, ton propre plan, ta propre méthodologie […] finir le travail, rendre l'App
fonctionnelle, corrigé et sans bug le plus rapidement possible ». What that method cost, in his words:
« une méthodologie chronophage qui ne produisez moins qu'elle passé son temps en relecture,
corrections et attente de validation ».

## The aim

`develop` and the preprod stable, every main journey working end to end, so that he can test the
preprod and then decide the switchover of production to v1. Nothing else is a goal: no register to
keep, no reading to owe, no rule to add.

## Authority — his words

- `docs/reference/product-intent.md` (constitution) and `operator-method.md` § 1 and § 3 are his,
  amended by him alone. Where `operator-method.md` describes the orchestrator, the auditor, review
  rounds or a dispatch record, his words of 2026-12-25 above replace it; his rulings on the PRODUCT
  stand (never lose a file, French-only releases, the ratio, the preprod kept coherent).
- The maquette (`webui/design/`) is the v1 frontend, developed together with its backend; what is in
  it is validated.
- He decides the functional. Everything else goes on without him: decide, merge, deploy `develop` to
  `main` and to the preprod. Deploying to `prod`, the switchover, moves on his word only.
- A question to him is rare, explains itself fully, and never blocks the work that does not depend
  on it.

## The method

1. **The running application is the truth.** A defect exists when it was seen on the application
   (a journey played, a screen read, a log) or when the code shows it can lose a file, spend his
   ratio or break a seeding obligation. Reading code to find more defects is not work to do while
   a journey is broken.
2. **The journeys.** The product is done when these work end to end on the preprod; each is played
   for real on dev first (`IMPLEMENTATION.md` holds their state):
   sign-in (password, Plex) · add a film: search, download, filing, Plex · follow a show and receive
   its episodes · Acquisition's three tabs tell the truth · library: browse, sheet, delete ·
   trackers, ratio and seeding obligations · settings (quality profile, ranking, trackers) ·
   Système and Maintenance · notifications · accounts.
3. **One list.** `BUGS.md` holds what is known broken, by gravity; a fixed entry leaves it in the
   pull request that fixes it. `IMPLEMENTATION.md` says where the product stands and what comes
   next. There is no other register: no dispatch record, no row per finding, no entry kept open for
   « a reading owed ».
4. **Few pull requests, large, by area of the application.** One agent, one area, one pull request
   into `develop`, with a regression test seen red for each defect fixed. Never one pull request per
   defect, never a chain of small follow-ups.
5. **CI is the gate, and only its required checks.** A pull request merges as soon as they are green
   (11 to 14 minutes). One more thing is asked ONLY of a diff that can delete, move, rename or
   overwrite a file, that spends the ratio, or that writes seeding obligations: the formal review. The
   diff decides, never the title: a pull request called a display fix that also moves a file goes
   through it. Its body names every path that deletes, moves or renames a file. One round, real defects
   only, while the checks run; it merges once the review's points are fixed. A display or a dependency
   change merges on its checks and its screenshots.
6. **The interface is checked on the real application**, by the journeys. In CI: vitest, the guards,
   and `tests/app_e2e`, the built application against a real v1 server (every main screen at 390 px).
   What a finger or an eye judges is read on tm-design.
   **A result is judged against his real use** (the operator, 2026-12-30). What it should be is
   written before looking, from another source than the application. Every result is explained, an
   empty one and a found one alike: neither is good news by itself. A small correction goes ahead; a
   large one is measured, then discussed with him before it is made.
7. **Agents.** The session doing the work decides alone how many agents it starts and for what;
   there is no orchestrator, auditor or coordinator round to wait for, nor a review but the one of
   point 5. A delegated
   job comes back with what was changed and what was seen, and the session that delegated it answers
   for it.
8. **One replay for a group.** dev is a single environment and restarts at every merge: nothing
   merges while a replay runs on it. The pull requests that are ready merge together when it ends,
   one replay covers them all, and the preprod is deployed at once when it holds (the operator,
   2026-12-28: « passe en staging dès que possible »).

## The environments

| Environment | Role | Rule |
| --- | --- | --- |
| dev (`tm-design`, `develop`) | the workshop | agents test here; what a test leaves behind is removed by who made it |
| preprod (`tm-staging`, `staging`) | his, to test | deployed after each green group of merges; no agent test runs on it; it holds nothing he did not put there, save what its deployment needs |
| prod (`tm`, `prod`) | what works today (v0) | untouched until his word; a production fix is a hotfix cut from `prod` |

The preprod is told « ready to test » only after its screens were read at phone width after the
deployment, and never by the hour of a deployment.

**Before a delivery**, the version is replayed on an isolated copy of the preprod: `./play.sh <ref>` in
`tools/preprod-play` of the `review-archive` repository, about 25 minutes; exit 0 nothing failed, 1 something
failed, 2 it could not be played.

## His ratio

dev and the preprod download on his real tracker accounts. No agent starts a download without his
accord, with one standing allowance (2026-12-25): tiny test releases, 1 to 2 GB in all. Before a
test, read the sandbox's active follows and pending requests; after it, remove the follow and leave
the torrent seeding until its obligation is met. An application is never switched off, capped or
paused to contain a test.

## The flow's scripts

`feature → develop → main → staging → prod` (`docs/features/git-flow/DESIGN.md`). Every step run by
hand is a plain script any session runs from any clone, with `gh`
signed in (his 10-01: « des scripts à lancer au besoin que l'orchestrateur ou tout autre agent peut
également appelé »). Each refuses with one line saying why, pushes nothing with `--dry-run`, and never
forces.

| Step | Invocation | Who, when |
| --- | --- | --- |
| Deploy `develop` to `main` | `scripts/promote.sh main [<sha>]` — `develop` → `main`; refused unless the whole suite passed at the sha, in `develop`'s CI push run there or, when that run stood down, in the pull request's run of the same tree (every `test-shard` and `test`; the run is printed), and every commit is a merged PR into `develop` whose required checks were green (a PR listed with its reason in `scripts/promote-exemptions.txt` skips that test and is printed at each deployment; an entry is added by a PR) | any session, at each green `develop`, before deploying the preprod |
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
| Before a push | `make lint` · maquette `npm run typecheck && npm test` · pytest of the touched modules | 1–2 min |
| Push (hook) | ruff, mypy | < 1 min |
| Before a pull request | `make check`: lint, the cheap guards, frontend (typecheck, vitest, OpenAPI and contract-type drift) | ~2 min |
| CI | lint, mypy, pytest, guards + no-French, frontend, pip-audit, licenses, gitleaks, the built application in Chromium against a real v1 server (`app-e2e`); all of it again on `develop` after a merge whose tree no pull request run tested whole | about 7 min |

A pull request runs only the Python tests in relation with its diff, plus the cheap pins
(`scripts/choose-tests.py`; the map: `docs/reference/testing.md` « CI: the related tests »); an
unknown, deleted or file-destroying path runs the whole suite. The label `full-suite` forces the
whole suite on a pull request; a pull request into `prod` (a hotfix) always runs it. Work gathers on
a wave branch; a push to a draft runs no CI, the label `run-ci-on-draft` asks for one (once the wave
is closed; removed and put back to ask again), leaving draft keeps the green of the same head, the
wave's one pull request carries `full-suite`, and `develop` does not run the same tree twice (`docs/reference/testing.md` « One run per tree »); any other merge
runs the whole suite in eight shards balanced on measured times. `promote.sh main`,
`staging` and `prod` refuse a sha no run planned and passed the whole suite on
(every shard, `test`, and the run itself, its coverage threshold included), and print the run they
read: the first deployable commit is the squash of the pull request that brought the gate
(torrent-mate#1451); an older one has no shard to show. The way back to the previous version
(`docs/reference/operations.md` « The way back ») moves no branch and never runs `promote.sh`, so
the gate does not stand in its way.

The pytest runs on GitHub, not on the machine that also serves production. A
new guard or check comes only from a defect that reached him or the product (09-12).

## Defects

- A defect he or a tester (TM Bugs) reports enters `BUGS.md` the same day, in their words.
- A fix carries a regression test seen red before it, and repairs the cause; no instrument is built
  for one defect.
- `BUGS.md` and `IMPLEMENTATION.md` are updated by the pull request that changes what they say, or
  by one docs pull request after a group of merges; no check holds them.

## Code

- Durable text in English; only his two documents are French. UI copy in
  `webui/design/src/i18n/fr.json`, never in code; names in English (checked in CI).
- No backward compatibility (09-29). A route change ⇒ `make openapi`, commit the generated files.
- Conventional Commits, no version prefix, no AI attribution (`hooks/commit-msg`). A PR leaves
  `__version__` alone; the version rises once per release (`scripts/promote.sh release`).
- No date or hour is written from memory; git and file times give them.

## The machine

- Every `rg` has `--type py` or a `-g` glob (a 14 GB fixture). Heavy local runs go through
  `scripts/heavy.sh`, which admits them by budget: 8 cores, minus the reserves of what serves
  someone (Plex per session, Parsec while connected, qBittorrent while downloading, macOS), minus
  the runs already admitted, each class at its declared cost; `--budget` prints it. Plex is
  followed on its own signal, not a calibrated share (10-01): a direct play holds 0.3 core, a
  transcode 1 at its start; while a transcode that is not throttled runs under speed 1.5 no run is
  admitted, and under 1.1 the most recent run heavy.sh admitted is stopped (SIGSTOP) until the
  speed is back above 1.5, then continued. Tools default to half the processors. Kill what you start (his 09-02: « Toujours nettoyer […] TOUT ! »).
- The queue is first-in first-out, and a run is a `test` or a `build` (`--class`, `test` by default).
- Building agents have no fixed ceiling (10-01): one more only while `memory_pressure` is normal,
  its heavy runs waiting their turn in `heavy.sh`'s budget.
- Never a server on 8710/8711; never qBittorrent's localhost bypass; `personalscraper run` in the
  foreground. The machine reboots every Monday at 05:00.
