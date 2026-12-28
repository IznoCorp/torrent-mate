# Backend demands — architecture and design, for the backend brief

**What this file is.** The maquette replaces the shipped frontend, and **the backend follows the
interface** (`product-intent.md` §15): the engine is adapted to what the frozen interface needs,
after the interface is frozen and validated. Two registers already carry the OPERATION-level
demands — `frontend-backend-demands.md@8b92126a1` (computed from the two OpenAPI contracts) and
`frontend-backend-demands-stream.md` (the event stream, by hand). Neither can carry a decision of
ARCHITECTURE: a computed register knows paths and schemas, not « the pipeline becomes a tunnel per
media ». This file does.

**What it is not.** It schedules nothing. The maquette's lots carry the letter L; the backend's
work will carry another letter, in a **backend brief** written once the maquette is finished and
validated, which will take this file, the two registers and the maquette's contract as its inputs.
**Recording a decision here is not deciding its implementation** — that is taken in its time, by
that brief (operator, 2026-08-30). Every entry names the constitution section it comes from, so the
brief can read the reason and not only the requirement.

---

## 1. The pipeline becomes a tunnel per media — §20

- One execution attaches to ONE arrival and follows it to its assimilation and the validation of
  its Plex match (§4). Several tunnels run in parallel, bounded by a configuration variable (the
  number of concurrent tunnels); an arrival that meets the bound is **queued visibly** (§6).
- **A blocked tunnel is not a waiting process.** A block (a match to confirm, §3) ENDS the
  execution and **persists its state**; the tunnel resumes where it stopped once unblocked — by
  the operator, or automatically according to the block's reason. This asks for a persisted tunnel
  state with its step, its reason and what it needs to resume, and a resume verb.
- The single trigger authority stays single (NE-DOIT-PAS-7): one lock discipline for N tunnels is
  a design question for the brief, not a licence for a second mechanism.
- Open in the constitution, to be dictated: which block reasons resume automatically; a tunnel
  whose media disappears; the granularity for a series (episode, season, release).
- **What the interface will ask of the stream**: per-media progress events carrying the media's
  identity (`frontend-backend-demands-stream.md` § 1 already asks for it), a tunnel's block and
  resume as events, and the global levers' state.

## 2. The requester(s), and rights — §17

**Amended 2026-09-27** (organisation rulings 20–23; round 9 Q16; round 10 Q6, precised; L18's design amendment,
PR #618) — this section replaces the three-role-plus-two-options model dictated 2026-08-30 with the mechanism the
operator ruled on 2026-09-27; the roles it names are seed VALUES, not a fixed set.

- **Every acquisition has AT LEAST ONE requester, and MAY HAVE SEVERAL** (round 9 Q16 = B). A follow's own table
  of requesters: a new « Suivre »/« Ajouter » ADDS the connected user as a requester of the same follow, never
  replaces one; existing requests, which have none, are attributed to the Plex server's owner account (Izno). An
  account holding `acquisition.reassign` moves ONE requester off a follow/card onto another account; removing
  one's own follow removes only that requester, and the follow ends when the last one leaves; a followed film
  ends for every requester at its Plex confirmation.
- **A rights model where every access — a view or an act — is an ACL right, held by a ROLE, never directly by an
  account** (ruling 17, refined by ruling 20). An account holds exactly ONE role (ruling 20's own precision:
  « 1 seul »). Two roles are the system's, indelible: **Default** (every new account's — a first Plex sign-in
  with no other role — its rights are configurable, it cannot be deleted) and **Admin** (no rights list at all —
  it bypasses the ACL entirely, including a right created after the account signed in; it cannot be modified or
  removed). Every other role — Household member, Plex guest, and any variant the Operator creates for one
  account's own distinct rights (ruling 20's own example) — is ORDINARY configuration, managed from Comptes: its
  name, its rights, and which accounts hold it. What the first drawing called a per-account "option" (see
  others' acquisitions; set the quality profile of one's own; a pause preference, added 2026-09-27, round 10 Q6)
  is now a RIGHT some roles hold and others do not — never a boolean on the account row.
- **`GET /api/auth/me` must carry the role's NAME (display only, never compared), the account's closed set of
  rights, whether a Plex account is linked and which, the account's ENTRY PAGE, and the instance's forbidden-writes
  list** (below) — one read, one authorisation path (NE-DOIT-PAS-7); every mutating operation is authorised
  against the requester(s) where the clause says « ses propres acquisitions », now a MEMBERSHIP check against the
  requesters list, never equality with a single field.
- **A role that opens no page** (the Default role emptied of even `library.read`, or any other role reduced to
  nothing) sends the account to a DEDICATED route saying so, with sign-out only — never a refusal at sign-in
  (ruling 22, precised).
- **Per-requester settings, with priority rules** (round 10 Q6, precised): only a requester whose ROLE holds the
  quality right has a quality setting on an acquisition, and only those enter « the highest wins »; a pause
  preference the same way — « paused » holds only when every requester who holds the pause right has asked for
  it. Setting either is itself a role right, never a default anyone gets.
- **Escalation** (round 9 Q14 = A, if the frontend's own measure holds it to one phase, else B — see L18's plan):
  a manager who does not hold the Admin role creates, renames or assigns only a role whose rights are a SUBSET of
  their own role's, never modifies their own role, and never touches an account whose role is Admin (the
  auditor's coherence round, M7). The backend refuses a violation server-side; the frontend greys it, never
  trusting the client alone.
- **Plex SSO is added, not substituted — and the door is the account's sign-in kind, not a right.** The ACL
  right `auth.password` first drawn here is RETIRED (the operator, 2026-10-03: « A, oui on n'a pas le droit de se connecté par mot de passe si on est un compte Plex, on propose forcément le SSO »). Every
  login is an e-mail; an account's `signInKind` says how it signs in: `owner` — the managed Plex server's owner,
  by Plex SSO and a fallback password replaced only by a command on the server; `plex` — an identity with access
  to the server, by Plex SSO only; `local` — an e-mail that is no user of the server, by password only, never
  linked, given a PROVISIONAL password by an Admin in Comptes at creation and on a reset (`resetAccountPassword`),
  changed by the account itself in Profil (`changeOwnPassword`). A Plex identity without access to the server is
  refused, and every unauthenticated sign-in failure answers the one code `auth.refused` (O-K1-4,
  anti-enumeration). `signIn` declares one 403, `request.cross_origin`, for a POST from another origin — it depends
  on the request's origin, never on the credentials, so no credential failure is a 403. When a local account's e-mail becomes a user of the server it is linked, SSO becomes
  mandatory and its role drops to its Plex kind's starting role (`Role.defaultFor`) until an Admin promotes it.
- **The staging read-only role becomes a PER-INSTANCE LIST of forbidden writes, not a single boolean ceiling**
  (ruling 23, superseding the earlier reading): the current `:8711` instance's own list names every write; the
  future PREPROD environment's list names deletion in the library ALONE — preprod files into ITS OWN library (its own
  disks since 2026-10-02, `docs/reference/rulings/backend-2026-10-02.md` Q13: replace a film, merge a series, rewrite NFOs) exactly as production
  does into its own, and only an explicit DELETION in the library is refused there. `require_not_staging` is absorbed by the model reading this served
  list — one authorisation path, with a per-instance list, never two mechanisms (NE-DOIT-PAS-7). Since 2026-12-12
  every environment's list is EMPTY (the operator: « l'interdiction de certaines actions (comme la suppression)
  n'est plus néccéssaire »): the preprod and dev each write only their own stores, disks and torrent category, so the
  preprod deletes in its library like prod, and no instance is read-only.
- **A right is proved on both sides, separately** (§17): the action absent from the surface for the account
  without it, AND the call refused for one that forces it — on VIEWS too, not writes alone. The backend owes the
  second half.

## 3. A quality profile override per acquisition — §17, §9

- The maquette already offers « Profil de qualité » on an acquisition, landing on the choice of a
  profile. That choice is a **per-acquisition override** of the profile that applies to it — never
  an edit of the profile itself, which stays global configuration reserved to the Operator. The
  backend must persist the override on the follow and honour it on the whole acquisition path
  (§9, « le profil qualité est respecté sur tout le chemin d'acquisition »).

## 4. The ratio is steered — §18 (L16's demands)

- **Corrected 2026-09-27 (L16's redraw, F11).** The per-tracker policy (`min_ratio`,
  `min_seed_time`) is **already writable from the interface**: `updateConfigurationFile` (`PUT
  /api/config/files/{name}`) already writes `tracker.providers.<name>.economy.*`, and Réglages
  already offers these two fields as settings rows. **Only the ratio-alert threshold is missing** —
  a new key in the SAME `economy` block (`alert_threshold` or equivalent), never a second write
  path. The displayed ratio is the one the TRACKER recognises (NE-DOIT-PAS-1), never a locally
  computed figure, and — for a torrent cross-seeded onto more than one tracker — it is computed on
  the TORRENT'S OWN SIZE on each tracker, never on the tracker's download volume (organisation
  ruling 18, never a division by zero).
- `obligations`, `downloads` exist and are called by nothing yet; their shapes are the interface's
  to diverge from if the drawn surface needs more (D7). `stalled-grabs` also exists and is called by
  nothing, but is NOT this lot's operation (L16's redraw, F14) — its own rollup answers a different
  question, distinct from a torrent's own deferral reason (item below).
- **Dictated 2026-08-30 (§18 completed):** a per-tracker ratio-alert threshold and a push channel to
  carry it (**FCM, iOS and Android** — a platform demand); a ranking input that subtracts points from
  releases on low-ratio trackers. Per-tracker Download / Upload volumes and trend, and
  per-active-torrent deadline and ratio, must be readable.
- **Reshaped 2026-09-27 (organisation ruling 18, round 9 Q7 — replaces the prior « release verb »
  reading above).** « **Retirer de qBittorrent** »: a write that removes one or more qBittorrent
  entries (an original grab and every entry sharing its files — a grouped removal, round 9 Q7),
  files kept unless the box is ticked, answering which trackers still held a running obligation
  on what was removed so the interface can name them. An obligation ends when its torrent leaves
  qBittorrent, by this gesture or by the operator's own hand outside the interface — the SAME
  reconciliation demand as before (never a silent anomaly, NE-DOIT-PAS-5), now needing a STREAM EVENT
  as well, so a removed torrent's row can disappear live, without a refetch.
- **New, round 9 Q1 (2026-09-27).** A per-tracker HEALTH read: whether the tracker's identifier (API
  key, passkey) is refused, and since when — folded into the tracker-level summary read § 18 already
  asks for, never a separate operation.
- **New, L16's redraw (F14).** The pipeline's own `classify_deferrals` (read today by the watcher,
  exposed by no web route) must answer, on a route the interface can call: the KIND of a torrent's
  deferral (ratio, insufficient space, or missing content) and, for a ratio cause, the tracker's name
  and its obligation's own `min_ratio` — never the legacy top-level `ingest.min_ratio` key, which a
  card must not name.

## 5. Cross-seed is seen and decided — §19 (L17's demands)

**AMENDED 2026-09-27** on the operator's rulings of round 8, 9 and 10 (`docs/reference/operator-method.md`) and the
auditor's coherence round (M4, M5, M6, `docs/reference/rulings/coherence-2026-09-27.md`) —
`docs/features/maquette-l17/DESIGN.md@b657c5957` § 6.2 is the typed form of every row below; this section states the shapes only.

- **Nothing exists to call.** The maquette declares the routes its experience requires — the per-torrent,
  per-tracker state, the verb to prevent (a per-tracker switch, and a narrower per-torrent cut) and to provoke, the
  exclusion memory — and the engine's `CrossSeedInjected` / `CrossSeedRejected` events must reach the stream, beside
  a third, search-outcome event the maquette invents standing in for what the backend must emit once a search
  operation exists. NE-DOIT-PAS-8 is the hard limit on any automation the surface offers.
- **Dictated 2026-08-30, amended 2026-09-27 (§19 point 5):** cross-seed runs AUTOMATICALLY, active by default AT THE
  SWITCHOVER (never before — the operator's own live switches, off today, are untouched example values, not his
  choice, round 9 Q9), with a per-tracker off switch — a config WRITE per tracker, cutting NEW cross-seeds only,
  with an option to also stop the ones already running (round 9 Q5) — and a per-torrent, per-tracker state carrying
  SIX states (« actif », « stoppé », « tracker sans cross-seed », « erreur de cross-seed », « sans correspondance »,
  « pas encore cherché », round 8 OPEN 5 and round 10 Q5), each pair's `stoppedAt` and closed `stopCause`
  (`switch` | `removed`) kept by the backend (round 8 OPEN 6 = B — « stoppé » is read by history, never by cause).
  **The engine must attempt every ELIGIBLE, switched-on tracker**, not stop at the first verified injection as it
  does today — the state is per (torrent, tracker) pair, not per torrent alone.
- **A narrower stop, per pair.** Cutting a torrent's cross-seed on ONE tracker removes its qBittorrent entry WITHOUT
  its files, closes any running obligation there « libérée » (never left in breach, M4), and marks the pair
  « stoppé » with its date (round 9 Q8). Every obligation-ending gesture the interface confirms — this cut, or
  L16's own « Retirer de qBittorrent » — closes « libérée », never « en infraction », and the confirmation names
  every tracker with a running obligation whenever one exists (M4, round 9 Q7).
- **A memory of every cut.** Cutting a torrent's cross-seed on a tracker EXCLUDES that pair from the engine's future
  passes; a title-wide « Ne plus partager ce titre » excludes it on every tracker; both undo, at any time, without a
  confirmation on the undo itself (round 9 Q11). A backend exclusion list, keyed by (torrent, tracker) and by whole
  title, with its write and its undo, is a new demand — nothing today keeps such a list; the engine's own
  `exclude_recent_search_days` is a TIME window on the automatic sweep, never a permanent exclusion, and a
  hand-provoked search is bounded by the quota and the delay ONLY, never by that window.
- **The badge counts failures, not every refusal.** The Trackers badge's cross-seed term reads a count already
  narrowed to two of the engine's reason families (« the attempt failed », « the engine could not finish », plus
  `recheck_failed`, reserved and unreachable today) — an ordinary mismatch (the files are not the same) and « sans
  correspondance » never move it. **A reserved slot in the same closed set** stands for a future upload-to-tracker
  or tracker-side torrent-creation failure (round 8 Q18 = B: a separate lot, proposed L23, after L18) so that lot's
  landing needs no amendment to this shape. A failure is a STATE and leaves the count the moment its pair's own
  state changes, with no « seen » gesture (M5).
- **The media-sheet block is admin-only, and is L18's** (round 8, L17 OPEN 1 = B): no account carries a role in
  either contract today, only the instance's own deployment role — the block's route, gated by a named ACL right
  (organisation ruling 17/20), is drawn once L18's rights model exists, not before.
- **No feed** (round 8, OPEN 4 = A): the per-pair state already carries the date of an injection and the reason of
  a refusal; organisation ruling 12 keeps Système's history as the only trace of the past, and a feed would be a
  second one.

## 6. The failure SHAPE the binding lot must reconcile first — B-267

Latent today, fatal at switchover: `personalscraper/web` raises `HTTPException(detail=…)` and
FastAPI serialises `{"detail": …}`, while the maquette's `isRequestFailure` requires
`{status, title, detail}` — so against the real backend EVERY refusal (403 read-only, 401, 400,
409) fails the shape test, takes the outage branch and is QUEUED over an action the server
refused. The fix is one side's reshaping, and it is the binding lot's first gesture; the full
entry is `BUGS.md@bf159e854` B-267. The mocks emit the right shape, which is why nothing is wrong today
and why nothing will warn tomorrow.

## 7. A season is asked of a medium nobody follows — DOIT-3, §17, NE-DOIT-PAS-1

- **What the interface does.** The library's « Incomplets » lens and the media sheet both print a
  season an owned show is short of, and both offer « Récupérer la saison N » on it — **whether or not
  the show is followed**. The operator ruled it on 2026-09-11: « offer it — the backend follows ». The
  act IMPLIES the follow: taking a season of an owned show nobody follows begins following it, then
  asks for the season. DOIT-3 is « agir là où l'on observe », and the hole is observed in the library
  long before anyone has followed the show; an owned, incomplete show is identified by construction
  (its sheet, its year, what is held against what has aired), so there is nothing to resolve first.
- **What the backend has.** `POST /api/acquisition/follows/{followed_id}/seasons/{season}/grab`
  takes an INTEGER follow rowid and enqueues a season wanted « for a followed series ». A medium
  nobody follows has no rowid at all, so the operation cannot even be addressed for it — this is
  not only § 2b's spelling demand (a title where a rowid is wanted), it is a subject the operation
  does not accept.
- **What it must accept.** The season of a medium the library OWNS, followed or not. When no follow
  exists the operation creates one — a show follow, attributed to the requester (§17) — and then
  enqueues the season, as ONE act: a follow created and a season not enqueued must never be answered
  as the act having happened (NE-DOIT-PAS-1). Addressing the medium rather than a follow row is the
  brief's to design; the maquette's contract keeps the follow address and says, in
  `grabSeasonForFollow`'s `followedId`, « the medium; it is followed by this act if it was not
  already ».
- **What it must answer.** Whether THIS act began the follow — `newlyFollowed` in the maquette's
  contract, true on the queued path as on the direct one. The interface chooses its sentence by it:
  a follow begun is a second fact and is said, never left for the reader to infer.
- **An input the brief needs first**: `absorbed_count` must count the same « manquants » the
  surfaces print. Today the maquette's own two season families disagree on 13 of 49 seasons, and
  which one is right — episodes AIRED or episodes in the CATALOGUE — is the operator's question
  (`BUGS.md@bf159e854` B-380).

## 8. What the existing operation-level registers already ask, and this file does not repeat

`frontend-backend-demands.md@8b92126a1` § 1–3 (operations the interface requires and the backend lacks,
renamed properties, pre-formatted fields) and `frontend-backend-demands-stream.md` § 1–7 (the
event's subject, a progress channel, the §18/§19 events, a service that stopped answering, the
ownership index, a richer hello). This file adds the decisions those registers cannot express.

## 9. A resolve has an inverse — DOIT-7

- A resolve needs an inverse, « remettre en attente »: the maquette answers a candidate picked on the resolution card with a message carrying « Annuler », and today holds the send back for the undo window because `continueStagedMedia` has no operation that puts a settled folder back in the queue (B-393).

## 10. Year and kind, on every card that carries neither today — ruling 55, reading B, dictated later

- `QueueCard`, `LibraryItem`, `LibraryRow` and `IncompleteShow` are asked to carry a medium's `year`
  and `kind` (film or series) as first-class fields, not derived from a title string or skeletoned
  in after the fact. Reading (A) of ruling 55 (L13a) accepted the tap priming title and poster only,
  with year/genre/synopsis/cast in flight behind a skeleton — this entry is reading (B), the
  standing demand the operator has yet to dictate a date for: that a list card need not wait on a
  network read for the two facts a reader uses to tell two media of the same title apart.

## 11. An exact-title membership read, not a fuzzy one — b·10-bis

- The follow panel's owned cells and « Voir la fiche » are read TODAY off `LIBRARY`, `INCOMPLETE`
  and `knownMedium` — engine-held fixture state a title string indexes loosely. L13's b·10-bis
  phase replaces that with an EXACT-TITLE (+ year) membership read against the served library, the
  same identity the media sheet already resolves by (rulings 41, 53). The backend brief inherits the
  demand this exposes once the fixture is gone: a membership query keyed by the medium's provider
  identity (provider + id, TVDB first for a show — Q15), not by a title, exact or fuzzy; the
  contract carries it (`readLibraryMembership`).

## 12. The global levers and the history's four gaps — §20, DOIT-6, L20

- **The parallelism bound does not exist in any configuration file.** §20-1 makes it « une variable
  de configuration réglable »; measured, no `pipeline.json5` exists among the 19 files and no topic
  of the settings read answers it (`docs/features/maquette-l20/DESIGN.md@60c6d9b1d` § 8.3). The
  design proposes a new key `pipeline.tunnels.max_parallel` (type `number`), filed in the `service`
  topic (« Ce qui tourne »); the topic assignment is the settings feature's catalogue to confirm.
- **A failed run's steps carry no failing step.** `GET /api/pipeline/history/{run_uid}` answers a
  failed run's `steps_json` empty; the interface draws the error whole and marks no step, honestly,
  but a real reading needs the steps up to and including the one that failed, named (ruling 7,
  `docs/features/maquette-l20/RULINGS-L20.md@60c6d9b1d` #7).
- **`RunSummary` carries no blocked count.** The maquette's composed line (« 1 rangé · 1 bloqué · 1
  min 44 ») is honest for its seed only: the real verify step has no blocked count, so a real run's
  line loses « N bloqué ». The backend owes the counts on the summary, not only inside the detail's
  `steps[]` — reading each row's detail to compose one list is N+1 reads.
- **A maintenance run's lock is invisible where the locks are drawn.** `GET /api/maintenance/locks`
  answers `held` from the pipeline's own state only; under a running MAINTENANCE command (the
  veille, for instance) the endpoint still answers `held:false`, so the interface cannot draw
  « Pris » for a maintenance lock a hand can otherwise reach (`r1-C.md` finding C3). The lock this
  route answers needs to reflect a maintenance run's hold, not the pipeline's alone.

**Already covered, not repeated here**: a second PIPELINE pass answering 409 always, with queuing
reserved for a MAINTENANCE lock, is §1's own single-trigger-discipline point — « one lock
discipline for N tunnels is a design question for the brief, not a licence for a second
mechanism » — which L20 confirmed rather than found (`DESIGN.md@60c6d9b1d` § 3.2 point 3, ruling
L20-8).

## 13. `PendingDecision.kind` should be an enum, not a string — L13r r·7

- `features/arrivals/resolution-cards.tsx`'s candidate card casts `decision.kind` to
  `"movie" | "show"`, because the contract types `PendingDecision.kind` as a plain string. A demand
  for the backend, not a product change: the two values the product already narrows it to are the
  whole of the field's range (`docs/features/maquette-l13/RESUME-L13r.md@08400a22a`, r·7).

## 14. A season recovery is exclusive of its own episodes — §20 (operator, 2026-09-29 17:4x)

- **What the interface will show** (a drawing queue item, not this file's): the season row and one
  « En vol » card for the SEASON as a whole, while its recovery runs.
- **What the engine must guarantee.** While a season recovery is in progress for a followed series,
  no episode of that season is grabbed in parallel — the operator's verbatim: « on doit s'assuré
  qu'aucun téléchargement d'épisode de la saison se lance en parallèle ». This settles, for the
  season case, part of §20's open question on a series' granularity — episode, season, or release:
  a season-level tunnel EXCLUDES the per-episode grab path for its own episodes while it runs.
- **It must honour the existing season-pack guards, not bypass them**: the series-title guard on a
  season pack (the Groos/Groot incident, PR #489, `filter_to_season`) and the incomplete-pack
  fallback that re-enqueues exactly the episodes a closed season journey is still short of (#542).
  The exclusion and these guards act on the same subject — a season's episodes — and the brief
  designs how they compose: an episode a fallback re-enqueues is not a violation of the exclusion
  when the season recovery that owns it is the one re-enqueuing it.
- Open for the brief: what marks a season "being recovered" (a tunnel state, a flag the per-episode
  grab path reads), and what happens to an episode of that season already queued when the season
  recovery starts.
- **Resolved, conformity OPEN 6 = A (operator, 2026-09-29 22:0x).** During a whole-season recovery,
  a single episode's own acquisition card of that season is ABSORBED by the season's card — its
  journey points to the season's — and the engine refuses to grab that episode on its own. The
  season-recovery design's own proposed rows land here as the demand
  (`docs/features/maquette-season-recovery/DESIGN.md@b657c5957` § 6, cited, not copied):

  | Demand | What the engine must do | Why |
  | --- | --- | --- |
  | **SR1 — the pointer on the card** | serve, on each queue card, `season`, `episode` and `absorbedBy` (the covering acquisition), from the wanted row's own columns — extended by DECIDED 5 (Q18 = A): the interface reads the served link as is and compares no label | the card is absorbed and its journey points to the season's; the engine already holds `absorbed_by` |
  | **SR2 — a grabbed episode at the ask** | decide and serve what a season ask does to an episode already `grabbed` (absorbed with its torrent left running, or cancelled), and mark it absorbed either way | « aucun téléchargement … en parallèle »; R5 covers only open wanteds |
  | **SR3 — the per-episode path refuses** | while a season wanted is open, the per-episode enqueue and grab paths skip that season's episodes — including an episode with no wanted row at the ask | this section's own bullet above, made precise: `detect.py`'s episode path reads no season row |
  | **SR4 — a journey per acquisition** (decided, OPEN 1 = A) | the journey read keyed by the acquisition (wanted row), not the title, with the release it followed and its own rung times; the card serves that release as `release` (the season's pack for a season, the episode's own for an episode; null until one is taken) | the season-recovery design's own § 0.1; the reader's round of 2026-09-30 found two journeys naming one constant release with one set of times |
  | **SR5 — who launched it** (DECIDED 6, Q19) | record on the wanted row whether a person's ask or the engine's rule (R4, `detect.py:655–740`) created it, and serve it on the card as `trigger` (`manual` / `automatic` / null) | Q19: « pour pas que je me demande qui à demandé la saison entière alors que c'était un process auto »; the engine records no such column today |
  | **SR6 — a release names its season and episode** | serve `season` and `episode` on each row of the release read (`GET /api/acquisition/releases`), parsed once by the engine | the picker refuses a release a season's recovery covers, and today reads its episode off the release's NAME (`SxxEyy`) — the interface parsing a name is a label compared, which DECIDED 5 refuses |

## 15. Système's facts are state CODES, the interface owns the words — conformity OPEN 2 = A (operator, 2026-09-29 21:5x)

- The engine sends STATE CODES for Système's own facts (reachable, on time, nearly full, and every
  fact of that shape) — never a rendered sentence of its own.
- The interface is the ONLY place that owns the words: `fr.json` gives each code its one word, so a
  Système fact renders through the SAME i18n path every other engine-sent code already does.
- This is a decision, not yet a served demand: no route Système reads today separates a fact's CODE
  from its rendered word. The operation-level shape belongs in the fitting register
  (`frontend-backend-demands.md@8b92126a1` or its stream counterpart, § 8 above) once one is drafted; this
  file states the decision the drafting is held to.
