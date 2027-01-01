// design/src/features/releases/releases-screen.tsx
// Legacy `openReleases(title)` (`refonte.html@60530dbd8`) — "choose another release" —
// reborn as a real route (`/releases/$title`) and a final component. Markup
// is TRANSPLANTED, not translated: every tag, class and data-attribute below
// is the one the legacy screen drew, so the same stylesheet applies
// unchanged. `data-key="releases:" + key` is an identity this screen never
// had — the legacy `openScreen(html, undefined, () => openReleases(titre))`
// passed no `cle` at all — added here because a router-owned screen needs one
// to answer `.screen.open[data-key^="releases:"]` the way every other
// migrated screen already does (see `shell.tsx`'s dispatcher rewrite).
//
// The `.rel` rows are release CANDIDATES, not media cards — no poster, no
// `data-mediasheet`/`data-panel`. `data-pick-release` (pick this release) and
// `data-profile` (open the quality profile) carry NO onClick: the
// document-level click delegation the legacy engine still runs is the seam
// this screen leans on, exactly as `media.tsx` and `profile.tsx`.
import type { TFunction } from "i18next";
import { awaitsRelease } from "../../lib/arrival-slots";
import { dateLabel } from "../../lib/clock";
import { SurfaceError } from "../../ui/state-surfaces";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Fragment } from "react";
import { useParams, useSearch } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { useReleases } from "./queries";
import { useNoTrackerOn } from "./no-tracker";
import { ofMedium, openItemsOf } from "./open-items";
import type { Release } from "./types";
import { episodeSeason } from "./season";
import { actionButton, backAction, body, chip, emptyNote, qualityHint, resultCount, screen, screenBar, scrollport, screenBarNote } from "../../ui/variants";
import { releaseName, releaseRow, releaseScore, releaseTags } from "../../features/releases/variants";
import { Icon } from "../../ui/icon";
import { bridge } from "../../lib/shell-doors";
import { costChip } from "../../lib/ratio-cost";
import { baseTitle } from "../../lib/titles";
import { readsTheMocksSample } from "../../lib/mock-sample";
import { useAcquisitionQueue } from "../../lib/queue";
import { useStoreContent } from "../../lib/store-access";
import { liveCards, tabHolding } from "../../lib/arrival-slots";
import { useFollowOf, useFollowsRead, useRequestOf } from "../../lib/own-quality";
import { heldRights } from "../../lib/account";
import { isOwn } from "../../lib/rights";
import { followKeyOf } from "../../lib/follow-key";
import { costDoor, heldPickSentence, keptForTheirSize, nothingOnTrackers, nothingSought, ownNextSearchSentence, refusalSentence, unansweredOf, unansweredSentence, unconcludedSentence, waitsForAPick } from "../../lib/follow-outcome";

/**
 * The whole-season recoveries live for one medium — a series' alone: a film has
 * no season, and its release list is never refused.
 *
 * @param followKey The medium's key.
 * @returns Each season recovered, with the dial that lands on its card.
 */
function useSeasonsRecovered(followKey: string): Map<number, string> {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data: queue } = useAcquisitionQueue(scenario);
  const recovered = new Map<number, string>();
  if (queue === undefined) return recovered;
  for (const card of liveCards(queue)) {
    if (!ofMedium(card, followKey) || card.season == null || card.episode != null || card.acquisitionId == null) continue;
    // THE DIAL NAMES THE CARD BY THE ID IT SERVES (served-state P2), as `data-acquisition` carries it.
    recovered.set(card.season, `${tabHolding(queue, card.acquisitionId) ?? "now"}:${card.acquisitionId}`);
  }
  return recovered;
}

/**
 * Whether a card's release is already taken: its « attrapé » rung is passed.
 *
 * @param card A card of the queue.
 * @returns True once its grab is done.
 */
function pastGrab(card: { ladder?: readonly { rung: string; state: string }[] | null }): boolean {
  return (card.ladder ?? []).some((rung) => rung.rung === "grabbed" && rung.state === "done");
}

/**
 * What the picker says of a medium nothing was searched for, or whose last search concluded nothing.
 *
 * @param awaited The follow, or the card of a request with no follow, which carry the release date still ahead.
 * @param searches How many searches ran for the follow; undefined where none stands.
 * @param t The translation function.
 * @param unconcluded What the follow says of a last search that concluded nothing (`unconcludedSentence`), which no
 *   count of concluded searches tells.
 * @returns The sentence, or null where a search has concluded or nothing says otherwise.
 */
export function unsearchedSentence(
  awaited: { releaseDate?: string; releaseUndated?: boolean; releaseUnread?: boolean } | null, searches: number | undefined, t: TFunction,
  unconcluded: string | null = null,
): string | null {
  if (awaited !== null && awaitsRelease(awaited)) {
    return awaited.releaseDate === undefined
      ? t(awaited.releaseUnread === true ? "screens.releases.notReleasedUnread" : "screens.releases.notReleasedUndated")
      : t("screens.releases.notReleased", { date: dateLabel(awaited.releaseDate) ?? awaited.releaseDate });
  }
  if (unconcluded !== null) return unconcluded;
  return searches === 0 ? t("screens.releases.neverSearched") : null;
}

export function ReleasesScreen() {
  const { title: raw } = useParams({ from: "/releases/$title" });
  // Defensive: `__screens.releases` already normalises on write, but an entry
  // reached by a typed/bookmarked URL did not necessarily go through it.
  const title = raw.normalize("NFC");
  const {
    icons,
  } = useEngineDrawing();
  const { t } = useTranslation();
  // FROM THE CACHE (invariant 4). A SERIES IS ASKED BY THE ITEMS ITS LIVE CARDS SERVE (row 836, L11).
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data: queue, isError: queueFailed, error: queueError, refetch: readQueue } = useAcquisitionQueue(scenario);
  // THE MEDIUM IS THE KEY ITS ADDRESS CARRIES (rows 736, 643): the cards, the follow and the search are read by
  // it, so two media of one title never share a picker. An address with no key names no medium: nothing is read.
  const { key: followKey = "" } = useSearch({ from: "/releases/$title" });
  const items = openItemsOf(queue, followKey);
  const { data: answered, isError: releasesFailed, error: releasesError, refetch: readReleases } = useReleases(items, followKey);
  // THE SEARCH WAITS ON THE QUEUE'S READ: it is not asked until the queue answers, so a failed queue read leaves it
  // unasked for good, and « Recherche des releases… » would be said for ever. Either read failing is the search failing.
  const searchFailed = releasesFailed || queueFailed;
  // NOTHING IS SAID OF THE PROFILE BEFORE THE ANSWER LANDS (row 903): « 0 candidats retenus par le profil de
  // qualité » and the empty note were drawn while the search was still out, a false sentence on every
  // « Chercher une autre release ». Pending, the screen says it is searching; failed, that the search did not answer.
  const landed = answered !== undefined;
  const bySeason = items !== null && items.length > 0;
  const RELEASES = answered ?? [];
  // WHILE A WHOLE SEASON IS RECOVERED, its episodes are not taken alone (17:36:
  // « aucun téléchargement d'épisode de la saison … en parallèle »): each release
  // of one of them keeps its row, and says why it cannot be taken — VISIBLE, never
  // quietly left out (DOIT-2, DOIT-12). A pack keeps its act.
  const recovered = useSeasonsRecovered(followKey);
  const coveredBy = (release: Release) => {
    const season = episodeSeason(release);
    return season !== null && recovered.has(season) ? season : null;
  };
  const covered = RELEASES.map((release) => coveredBy(release));
  const allCovered = RELEASES.length > 0 && covered.every((season) => season !== null && season === covered[0]);
  // AN EMPTY LIST SAYS WHY AS « SUIVIS » DOES (row 857): nothing on the trackers, or every release refused for its
  // audio, from the follow the server serves — never « 0 candidat retenu » beside « rien trouvé » for one fact.
  const follow = useFollowOf(followKey);
  // A SEASON ASKED ONCE is no follow, and has the same quality page.
  const request = useRequestOf(follow === undefined && followKey !== "" ? followKey : null).data?.[0];
  const profiled = follow ?? request;
  const rights = heldRights();
  const settlesProfile = profiled !== undefined && rights.holds("acquisition.quality.own") && isOwn(profiled, rights);
  // A SEARCH THAT CONCLUDED NOTHING SAYS SO, in the card's words: it is neither « never searched » nor the profile's doing.
  const inconclusive = answered?.length === 0 && follow !== undefined ? unconcludedSentence(follow, t) : null;
  // NO TRACKER SWITCHED ON IS THE CAUSE, where the page knows it: « sans conclusion » named none.
  const noTracker = useNoTrackerOn(inconclusive !== null);
  const unconcluded = noTracker ? t("screens.releases.noTrackerOn") : inconclusive;
  // NOTHING ON THE TRACKERS is no doing of the profile: no advice to widen it, the next search's date instead.
  const nothingThere = answered?.length === 0 && follow !== undefined && unconcluded === null && nothingOnTrackers(follow);
  const refused = answered?.length === 0 && follow !== undefined && unconcluded === null
    ? refusalSentence(follow, t) ?? (nothingThere ? t("screens.acquisition.noReleaseOnTrackers") : null) : null;
  const nextSearch = nothingThere ? ownNextSearchSentence(follow, t) : null;
  // A COST LIMIT REFUSED THEM ALL: the setting is the way out, never the profile.
  const cost = refused === null ? null : costDoor(follow?.searchRefusals, t);
  // NOTHING IS SOUGHT UNDER THIS TITLE: no standing follow carries it (the list is then never asked of the
  // server), or its follow wants nothing — and, either way, the queue holds nothing of it. The emptiness is not
  // the profile's doing, and « 0 candidat retenu par le profil de qualité » with « Élargir le profil… » blamed
  // it. Said only once the follows were read: a follow not read yet is not a follow that does not exist.
  // THE QUEUE IS READ BEFORE THE FOLLOWS ARE BELIEVED: a one-off request is never among the follows, nor is
  // another account's follow for an account that does not see the others', while their cards are in the queue.
  const followsRead = useFollowsRead();
  const cards = queue === undefined ? [] : liveCards(queue).filter((card) => ofMedium(card, followKey));
  // KEPT FOR A PERSON'S PICK: no name says which film of the title it is, so none is « retenue » and the engine takes none.
  // NOR IS ONE TAKEN THAT IS TOO LIGHT FOR ITS LENGTH, alone for its film, its episode or its season: it may be a fake.
  // A SERIES LISTS SEVERAL REQUESTS: only the releases of the one whose search said so are, by its own card.
  const lastRefusals = follow?.searchRefusals ?? cards.find((card) => card.searchRefusals !== undefined)?.searchRefusals;
  const light = RELEASES.map((release) => (bySeason
    ? cards.some((card) => card.season === release.season && (card.episode ?? null) === (release.episode ?? null)
      && keptForTheirSize(card.searchRefusals))
    : keptForTheirSize(lastRefusals)));
  const suspect = light.length > 0 && light.every(Boolean);
  const undecided = suspect
    || (RELEASES.length > 0 && RELEASES.every((release) => release.yearUnsaid) && waitsForAPick(lastRefusals));
  const unanswered = RELEASES.length === 0 ? null : unansweredSentence(unansweredOf(follow, cards), t);
  const sought = follow !== undefined && !nothingSought(follow.status);
  const held = heldPickSentence(follow?.pickHeld ?? cards.find((card) => card.pickHeld != null)?.pickHeld, t);
  // A RELEASE ALREADY TAKEN, NOTHING STILL SOUGHT: every card of the title is past « attrapé » and no standing follow
  // asks for more — a follow removed after its grab, whose candidates the server no longer lists. The profile
  // rejected nothing there; a card still searching keeps the count line, which is then the profile's own answer.
  const taken = cards.length > 0 && cards.every(pastGrab) && !sought;
  const acquiring = cards.length > 0 && !taken;
  const quiet = answered?.length === 0 && refused === null && followsRead && !sought;
  const idle = quiet && !acquiring;
  // NEVER SEARCHED IS NOT « NOTHING FOUND »: a film not out yet, or a follow no search has run for, has no candidate
  // for the profile to keep, and « Élargir le profil » would bring none. The screen says what it waits on, no more.
  // A PAUSED FILM NOT OUT YET says its date too; « no search has run » is said only where one is owed.
  const unsearched = answered?.length === 0 && refused === null
    ? unsearchedSentence(follow ?? cards.find(awaitsRelease) ?? null, idle ? undefined : follow?.searches, t, unconcluded)
    : null;

  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`releases:${followKey}`}
      aria-label={title}
    >
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.releases.back")}
        </button>{" "}
        <span className={screenBarNote()}>
          {baseTitle(title)}
        </span>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body">
          {/* THE RELEASE PICKED BEFORE WAS NOT TAKEN, AND WHY: said where another one is picked. */}
          {held === null ? null : (
            <p className={resultCount({ flush: true })} role="status" data-part="result/held">{held}</p>
          )}
          {landed ? null : searchFailed ? (
            <div data-part="result/pending" data-state="failed">
              <SurfaceError
                subject={t("screens.releases.subject")}
                failure={releasesError ?? queueError ?? undefined}
                onRetry={() => void (queueFailed ? readQueue() : readReleases())}
              />
            </div>
          ) : (
            <p className={resultCount({ flush: true })} role="status" data-part="result/pending" data-state="searching">
              {t("screens.releases.searching")}
            </p>
          )}
          {!landed ? null : unsearched !== null ? (
            <p className={resultCount({ flush: true })} data-part="result/count" data-unsearched="">
              {unsearched}
            </p>
          ) : idle ? (
            <p className={resultCount({ flush: true })} data-part="result/count" data-idle="">
              {t(taken ? "screens.releases.alreadyTaken" : "screens.releases.nothingSought")}
            </p>
          ) : refused !== null ? (
            <p className={resultCount({ flush: true })} data-part="result/count" data-refused="">
              {refused}
            </p>
          ) : (
          <p className={resultCount({ flush: true })} data-part="result/count">
            <b>{RELEASES.length}</b>{" "}
            {/* THE COUNT'S OWN FORM: « 1 candidat retenu », never « 1 candidats ». */}
            {allCovered
              ? t("screens.releases.allCovered", { season: covered[0], count: RELEASES.length })
              : t("screens.releases.rescount", { count: RELEASES.length })}
            {/* No server answers when it last searched: the age is the mocks' sample's. */}
            {!allCovered && readsTheMocksSample() ? ` ${t("screens.releases.sampleSearchAge")}` : null}
          </p>
          )}
          {/* A TRACKER THAT DID NOT ANSWER: its releases are not in this list. */}
          {unanswered === null ? null : (
            <p className={resultCount({ flush: true })} data-part="result/unanswered">{unanswered}</p>
          )}
          {undecided ? (
            <p className={resultCount({ flush: true })} data-part="result/undecided">{t(suspect ? "screens.releases.undersizedAll" : "screens.releases.yearUnsaidAll")}</p>
          ) : null}
          {RELEASES.map((release, index) => (
            <Fragment key={release.id}>
            {/* EACH SEASON HEADS ITS CANDIDATES, where a series is asked by season (row 836, L11). */}
            {bySeason && release.season != null && release.season !== RELEASES[index - 1]?.season ? (
              <p className={resultCount({ flush: true })} data-part="release/season">
                {t("screens.releases.seasonHeading", { season: release.season })}
              </p>
            ) : null}
            <article
              className={releaseRow({ best: index === 0 && !undecided && !light[index] })}
              data-part="release"
            >
              <span className={releaseName()}>{release.name}</span>{" "}
              <span className={releaseTags()}>
                <span
                  className={chip({
                    tone:
                      release.resolution === "2160p"
                        ? "success"
                        : release.resolution === "1080p"
                          ? "info"
                          : "neutral",
                  })}
                >
                  {release.resolution}
                </span>{" "}
                <span className={chip()} data-part="chip">{release.source}</span>{" "}
                {/* WHICH FILM OF THE TITLE IT IS, the name does not tell: said before it is picked. */}
                {release.yearUnsaid ? (
                  <>
                    <span className={chip({ tone: "warning" })} data-part="chip" data-chip="year-unsaid">
                      {t("screens.releases.yearUnsaid")}
                    </span>{" "}
                  </>
                ) : null}
                {/* TOO LIGHT FOR ITS LENGTH, beside another request's releases: said on it alone. */}
                {light[index] && !suspect ? (
                  <>
                    <span className={chip({ tone: "warning" })} data-part="chip" data-chip="undersized">
                      {t("surfaces.ladder.undersized")}
                    </span>{" "}
                  </>
                ) : null}
                {/* WHERE IT COMES FROM: the tracker weighs in the score, and it is the account a grab spends. */}
                <span className={chip()} data-part="chip" data-chip="tracker">{release.tracker}</span>{" "}
                {/* WHAT IT COSTS: free, in the tracker's own word; else its size counted, or unknown — never free for
                    want of an answer. */}
                {release.freeleech === true ? (
                  <>
                    <span className={chip({ tone: "success" })} data-part="chip" data-chip="freeleech">
                      {t("screens.releases.freeleech")}
                    </span>{" "}
                  </>
                ) : (
                  <>
                    <span className={chip()} data-part="chip" data-chip="ratio-cost">
                      {costChip(release.ratioCost)}
                    </span>{" "}
                  </>
                )}
                <span className={chip()} data-part="chip">{release.language}</span>{" "}
                <span className={chip()} data-part="chip">
                  {release.seeders} {t("screens.releases.sourcesUnit")}
                </span>{" "}
                <span className={chip()} data-part="chip">
                  {String(release.sizeGigabytes).replace(".", ",")}{" "}
                  {t("screens.releases.goUnit")}
                </span>{" "}
                <span className={releaseScore()}>
                  {t("screens.releases.scoreLabel")} {release.score}
                </span>
              </span>{" "}
              {/* « Retenue » is never said of a release the recovery covers. */}
              {index === 0 && covered[index] === null && !undecided && !light[index] ? (
                // WHEN THE RATIO'S COST PUT IT FIRST, the row says so: « la plus légère » would not be why.
                <p className={qualityHint()}>
                  {t(release.firstForCost === "freeleech"
                    ? "screens.releases.firstForFreeleech"
                    : release.firstForCost === "tracker" ? "screens.releases.firstForTracker" : "screens.releases.qhint")}
                </p>
              ) : (
                ""
              )}
              {covered[index] !== null ? (
                <>
                  <span className={releaseTags()}>
                    <span className={chip({ tone: "info" })} data-tone="info" data-part="release/covered">
                      {t("screens.releases.coveredBySeason", { season: covered[index] })}
                    </span>
                  </span>{" "}
                  <button
                    className={actionButton({ kind: "cardFoot" })}
                    data-part="card/foot"
                    data-go="acq"
                    data-dial={recovered.get(covered[index] ?? 0)}
                  >
                    {t("panels.journey.seeSeasonCard")}
                  </button>
                </>
              ) : <button
                className={actionButton({ kind: "cardFoot", tone: index === 0 && !undecided && !light[index] ? "solid" : "plain" })}
                data-solid={(index === 0 && !undecided && !light[index]) || undefined}
                data-part="card/foot"
                data-pick-release={index}
              >
                {undecided || light[index]
                  ? t("screens.releases.pickThis")
                  : index === 0
                  ? t("screens.releases.pickCurrent")
                  : t("screens.releases.pickAlternative")}
              </button>}
            </article>
            </Fragment>
          ))}
          {landed && !idle && unsearched === null && (!nothingThere || nextSearch !== null) ? <div className={emptyNote()} data-part="empty-state">
            {/* « None of them » needs some: an answer with no candidate says there is none. */}
            {/* The count line already said why the list is empty: the note does not say it twice. */}
            {refused !== null ? null : (
              <b>{t(answered?.length === 0 ? "screens.acquisition.noConformRelease" : "screens.releases.emptyTitle")}</b>
            )}
            {nothingThere ? nextSearch : cost !== null ? (
              <>
                {t(rights.holds("configuration.view") ? "screens.releases.emptyCostBody" : "screens.releases.emptyCostBodyRead")}
                {rights.holds("configuration.view") ? (
                  <button className={`${actionButton({ kind: "cardFoot" })} mt-5`} data-part="card/foot" data-open-setting={cost.setting}>
                    {cost.label}
                  </button>
                ) : null}
              </>
            ) : <>
            {t(settlesProfile ? "screens.releases.emptyBody" : "screens.releases.emptyBodyRead")}
            {/* A PROFILE IS A STANDING ACQUISITION'S: a follow's, or a season asked once. */}
            {/* AND ONLY ITS REQUESTER WHO CHOOSES ITS QUALITY MAY SETTLE IT: the page had nothing for anyone else. */}
            {!settlesProfile ? null : <button
              className={`${actionButton({ kind: "cardFoot" })} mt-5`}
              data-part="card/foot"
              data-profile={title}
              // THE PROFILE IS THE ACQUISITION'S, opened at its key (never at a title two media may share).
              data-follow-key={followKeyOf(profiled!) ?? undefined}
            >
              {t("screens.releases.openProfile")}
            </button>}
            </>}
          </div> : null}
        </div>
      </div>
    </section>
  );
}
