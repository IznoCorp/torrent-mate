// design/src/features/acquisition/resolution-screen.tsx
// Legacy `openResolve(cible)` (`refonte.html@60530dbd8`) — the arbitration screen —
// reborn as a real route (`/resolution/$folder`) and a final component.
// Markup is TRANSPLANTED, not translated: every tag, class and data-attribute
// below is the one the legacy screen drew, so the same stylesheet applies
// unchanged. `data-key="resolution:" + dossier` is an identity this screen
// never had — the legacy `openScreen(html, undefined, …)` passed no `cle` at
// all — added here because a router-owned screen needs one to answer
// `.screen.open[data-key^="resolution:"]` the way every other migrated screen
// already does.
//
// ── L'écran de résolution ────────────────────────────────────────────────
// One screen answers two questions that used to live on two pages: « what is
// stuck » and « which medium is it ». It is a SCREEN and not a panel — on
// `/medias` the arbitration appeared UNDER the list being read, and on a phone
// it was never seen.
//
// What it is asked about is a FOLDER. The name is set in the mono face and
// never cleaned up: it is what is on disk, and recognising it is the whole
// point.
//
// THE SCORE IS SHOWN ONLY WHEN IT SEPARATES. « Lucky » is the real case that
// settles this: four of its five candidates came back at exactly 1.00.
// Printing « 100 % » four times suggests a ranking that does not exist and
// invites the operator to trust it. When the leaders tie, the screen says so —
// and that sentence is the reason a human is being asked at all.
//
// NO « SUIVANT », AND NO « n SUR m EN ATTENTE ». Every exit returns to
// « À traiter », whose tab count carries the number; a count that leads nowhere
// is noise on a phone.
//
// Three ways out, and the third is the one that was missing: pick a candidate,
// search by hand, or LEAVE IT AS IT IS. The last exists in the engine
// (`dismissed`) and nowhere in the interface, so a folder whose automatic
// result was right had no way of being agreed with.
//
// Every way out carries NO onClick: the document-level click delegation the
// legacy engine still runs is the seam this screen leans on, exactly as
// `media.tsx`, `profile.tsx` and `releases.tsx`. `data-resolve` (pick this
// candidate) is read by the branch that treats `state.resolveTarget` as the
// folder and the attribute as the CHOICE — which is why the shell's
// `window.__screens.resolution()` door writes that target before navigating.
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useParams, useSearch } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { identityQuery, isNoLibraryFolder, isStaged } from "../../lib/library-identity";
import { useDecisions } from "./decision-queries";
import { canCorrect, CorrectionFiles } from "./correction-files";
import { addressedFolder, correctedOf, leftDecisionOf, pendingDecisionOf } from "./pending-decision";
import { useAcquisitionQueue, useStaging } from "../../lib/queue";
import { useUiState } from "../../lib/store-access";
import { Candidates, DecisionCard, ReleaseCard, folderName } from "./resolution-cards";
import { PlexNotFoundBlock } from "./plex-not-found-block";
import { plexFoundNothing, plexNoSection, plexUnrecognised } from "./card-markup";
import { REASON_TONE, reasonDetail, reasonLabel } from "./decision-vocabulary";
import { actionButton, backAction, body, emptyNote, qualityHint, ruleNote, screen, screenBar, scrollport, sectionHeading, sheetActions, type ChipTone } from "../../ui/variants";
import { Chip } from "../../ui/chip";
import { unreadOf } from "../../lib/unread";
import { Reading, SurfaceError, SurfaceUnread } from "../../ui/state-surfaces";
import { CardMeta } from "../../ui/card";
import { guidance } from "../../ui/variants/layout";
import { Icon } from "../../ui/icon";
import { Opener } from "../../ui/opener";
import { bridge } from "../../lib/shell-doors";
import { sharedFolderQuery } from "../../lib/staged-removal";
import { folderTitle } from "../../lib/titles";
import { asMediaKind, sheetLinkAttributes } from "../../lib/held-identity";
import type { FolderIdentity } from "../../lib/library-identity";
import type { PendingDecision, SettledDecision } from "./types";

/**
 * What the screen offers to choose among: the decision that waits, or the library medium being corrected with what
 * its last decision offered, the choice it kept, and what the providers offer now.
 *
 * @param waiting The decision that waits, if one does.
 * @param identity What was read of the medium being corrected, if one is.
 * @param former Its last decision, if it has one.
 * @returns The decision drawn; null where there is none.
 */
function offeredHere(
  waiting: PendingDecision | SettledDecision | null, identity: FolderIdentity | undefined, former: SettledDecision | null | undefined,
): PendingDecision | null {
  if (waiting !== null) return waiting as PendingDecision;
  if (identity === undefined) return null;
  const offered = former?.candidates ?? [];
  const known = new Set(offered.map((one) => `${one.provider}:${one.id}`));
  return {
    id: "", folder: identity.folders[0]?.path ?? "", mediaId: null, journeyId: null, kind: identity.kind,
    title: identity.title, reason: "", at: 0, kept: former?.choice,
    candidates: [...offered, ...identity.candidates.filter((one) => !known.has(`${one.provider}:${one.id}`))],
  };
}

/**
 * What is said where no candidate is offered: that the providers have none is said only when they were asked here and
 * were heard. A decision does not keep whether they were.
 *
 * @param identity What was read of the medium being corrected, if one is.
 * @returns The sentence's key.
 */
function noneWords(identity: FolderIdentity | undefined): string {
  if (identity === undefined) return "screens.resolution.noCandidates";
  return identity.providersAnswered ? "screens.resolution.correctNoCandidates" : "screens.resolution.correctUnanswered";
}

export function ResolutionScreen() {
  const { folder: raw } = useParams({ from: "/resolution/$folder" });
  const address = useSearch({ from: "/resolution/$folder" });
  // Defensive: `__screens.resolution` already normalises on write, but an entry
  // reached by a typed/bookmarked URL did not necessarily go through it.
  const folder = raw.normalize("NFC");
  const title = folderTitle(folder);
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  // THE DECISIONS COME FROM THE CACHE (invariant 4). `decisionPending` and
  // `DECISIONS_REGLEES` were the engine's, read straight off the fixture; the
  // same two answers are derived here from `/api/v1/decisions/`.
  const { data: decisions, isError: decisionsFailed, error: decisionsError, refetch: readDecisions } = useDecisions();
  // THE SCREEN HOLDS THE QUEUE IN THE CACHE, and draws nothing from it. Its
  // exits act on the queue — a pick and « Laisser tel quel » take the folder out
  // of BOTH lists it appears on, read from the cache — and a screen opened on
  // its own, from a cold link, is the one reader that would otherwise leave the
  // cache empty: the exit would then take nothing out.
  const ui = useUiState();
  const scenario = String(ui.scen) === "loaded" ? "loaded" : "";
  const stagingRead = useStaging(scenario);
  const queueRead = useAcquisitionQueue(scenario);
  const { data: staging, isPending: stagingOut } = stagingRead;
  const { data: queue, isPending: queueOut } = queueRead;
  const settledDecisions = decisions?.settled ?? [];
  // WHAT THE SCREEN WAS OPENED ON, for this folder alone: the card it was opened from names its staged medium and
  // its journey, else its address does; a medium left by another screen is not this one's.
  const here = String(ui.resolveTarget ?? "").normalize("NFC") === folder;
  const carried = (here ? (ui.resolveMedium as string | null | undefined) : undefined) ?? address.medium;
  const carriedJourney = (here ? (ui.resolveJourney as string | null | undefined) : undefined) ?? address.journey ?? null;
  // A PLEX MATCH TO CORRECT opens this screen on the identity held — the one the pipeline and Plex agreed on —
  // never on « no medium identified »: the pick is the correction, and « Chercher manuellement » names another.
  const heldCard = staging?.settled.find((card) => card.plexMatch != null && (typeof carried === "string"
    ? card.mediaId === carried : carriedJourney !== null && card.journeyId === carriedJourney));
  const held = heldCard?.plexMatch ?? null;
  // A folder either HAS a pending decision or it has none, and the screen must
  // not borrow one. Showing another folder's candidates would be the worst
  // possible lie on the one screen whose job is to name what is on disk. The
  // decision is joined to the folder's card by the staged medium they share:
  // the server keys it by the folder's staging path, which is not the card's title.
  const cards = [
    ...(staging?.stuck ?? []),
    ...(staging?.moving ?? []),
    ...(staging?.settled ?? []),
    ...(queue?.arrivals ?? []),
    ...(queue?.blocked ?? []),
    ...(queue?.inFlight ?? []),
  ];
  const medium = typeof carried === "string" ? carried : null;
  // ONE LEFT AS IT IS OFFERS ITS CANDIDATES AGAIN: a choice among them takes the folder up from where it was left.
  const waiting = pendingDecisionOf(decisions?.pending ?? [], folder, medium, medium === null ? carriedJourney : null) ??
    leftDecisionOf(decisions?.settled ?? [], medium);
  // A MEDIUM OF THE LIBRARY BEING CORRECTED: whatever was decided of it stays so until a candidate is chosen. One
  // whose decision waits is shown the same way: the choice moves the same files out of its folder.
  const opened = waiting || typeof carried === "string" ? null : correctedOf(folder, ui.resolveCorrection);
  const settledName = folder.startsWith("/") ? folderName(folder) : folder;
  const settledAlready = settledDecisions.find((one) => one.state === "resolved" && folderName(one.folder).normalize("NFC") === settledName);
  // OPENED BY ITS ADDRESS, reloaded or shared: where no decision and no card answers, the path itself is asked about,
  // once every read that could answer has.
  const addressed = opened || waiting || medium !== null || held || settledAlready || decisions === undefined || stagingOut || queueOut
    ? null : addressedFolder(folder);
  const target = opened ?? addressed ?? (waiting && waiting.mediaId === null ? { decisionId: waiting.id } : null);
  const { data: identity, error: identityError, refetch: readIdentity } = useQuery(identityQuery(target));
  const elsewhere = addressed !== null && isNoLibraryFolder(identityError);
  const corrected = opened ?? (elsewhere ? null : addressed);
  // THE FOLDER HAS ONE IDENTITY, whoever shares it: choosing one here names every season it holds.
  const { data: shared } = useQuery(sharedFolderQuery(waiting?.mediaId ?? null));
  const former = corrected && settledDecisions.find((one) => folderName(one.folder) === folderName(folder));
  const decision = offeredHere(waiting, corrected === null ? undefined : identity, former);
  // A FOLDER ALREADY SETTLED ASKS NOTHING: its decision says who named it and what, and none of the acts below
  // applies. A folder left as it was is taken up again from here, and a replaced decision says nothing of it.
  const settledHere = decision || held ? undefined : settledAlready;
  // THE STAGED MEDIUM « Ce n'est pas un média » files: the opening card's, else the waiting
  // decision's; unsaid where neither speaks, and the verb then asks the folder's own cards. A medium
  // the door kept for another screen's target says nothing here. WHERE IT IS NAMED AS NONE, the
  // folder has nothing in the staging area, and the act is not offered.
  const notMediaMedium = carried !== undefined ? carried : decision?.mediaId;
  // WHEN PLEX SHOWS NO ITEM FOR IT, no way out below applies: « Laisser tel quel » would confirm a
  // match that does not exist, a search would name another identity, and the folder is filed.
  const nothingFound = !decision && plexFoundNothing(held);
  // NOTHING IS KNOWN OF THE FOLDER BEFORE ITS READS ANSWER: « Aucun média identifié » and the acts beneath it were
  // drawn over a folder already settled, live until the decisions landed and for good where they were refused. The
  // cards count too: a decision is found through the medium they carry.
  // A LIBRARY MEDIUM IS NOT ANSWERED BEFORE ITS FILES ARE SHOWN; a staged one no card names has none to show.
  const identityUnread = target !== null && identity === undefined && !isStaged(identityError) && !elsewhere;
  // AND CARDS THAT COULD NOT BE READ leave its decision unfound: said, never « aucun média identifié ».
  const cardsUnread = unreadOf(stagingRead, queueRead);
  const unknown = !held && !decision && !settledHere;
  const unread = identityUnread || !held && decisions === undefined || unknown && (stagingOut || queueOut || cardsUnread !== null);
  // A FOLDER'S NAME NOTHING KNOWS is not there (any more): no card, no decision, no door that brought its medium. No
  // act is offered on it. A path keeps its ways out: a sorted folder no list names by it has its own.
  const gone = unknown && !unread && corrected === null && !folder.startsWith("/") &&
    carried === undefined && medium === null &&
    carriedJourney === null &&
    // A FOLDER NOTHING IDENTIFIES IS NAMED BY ITS OWN NAME, which its card bears as a title: it says the folder is
    // here, and no act is chosen by it.
    !cards.some((card) => card.title === folder) && // title-ok: whether the screen's folder is here at all
    ![...(decisions?.pending ?? []), ...settledDecisions].some((one) => folderName(one.folder).normalize("NFC") === settledName);
  // THE FOLDER'S OWN DECISION IS DRAWN ABOVE, never twice.
  const otherSettled = settledDecisions.filter((one) => one !== settledHere && one !== waiting && one !== former);
  // The legacy screen picked its own subject between `decision.folder` and
  // `state.resolveTarget`; here the ROUTE PARAM is the identity, and
  // the decision is found through that very `folder` — so the two legacy branches
  // are one value. A target the door could not resolve at all reaches this
  // screen as the legacy's own last resort, « élément inconnu ».
  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`resolution:${folder}`}
      aria-label={title}
    >
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.resolution.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body">
          <h2 className={sectionHeading()} data-part="heading">
            <code>{title}</code>
          </h2>
          {/* DECISIONS THAT COULD NOT BE READ are not « aucun média identifié »: the read says so, and is asked again. */}
          {decisions === undefined && decisionsFailed ? (
            <SurfaceError subject={t("screens.resolution.subject")} failure={decisionsError ?? undefined}
              onRetry={() => void readDecisions()} />
          ) : identityUnread && identityError ? (
            <SurfaceError subject={t("screens.resolution.identitySubject")} failure={identityError}
              onRetry={() => void readIdentity()} />
          ) : unknown && !identityUnread && cardsUnread !== null ? (
            <SurfaceUnread subject={t("screens.resolution.cardsSubject")} unread={cardsUnread} />
          ) : unread ? <Reading /> : null}
          {unread ? null : <p className={qualityHint()}>
            {decision
              ? corrected ? t("screens.resolution.correctHint") : reasonDetail(decision.reason)
              : nothingFound
              ? t(plexUnrecognised(held) ? "screens.resolution.plexUnrecognised"
                : plexNoSection(held) ? "screens.resolution.plexNoSection" : "screens.resolution.plexNotFound")
              : held
              ? t("screens.resolution.plexHeld", { title: held.title })
              : settledHere
              ? t("screens.resolution.settledHere")
              : t(gone ? "screens.resolution.gone" : "screens.resolution.noMediaIdentified")}
          </p>}
          {unread || corrected || !shared?.journeys.length ? null : (
            <p className={ruleNote()} data-part="resolution/whole-folder">
              {t("screens.resolution.wholeFolder", { label: shared.label })}
            </p>
          )}
          {/* NOTHING FOUND DRAWS NO ROW OF CHIPS: an empty one left a hole under the sentence. */}
          {nothingFound || unread ? null : (
            <CardMeta as="div" className="mb-6">
              {decision && !corrected ? (
                <Chip
                  tone={(REASON_TONE[decision.reason] ?? "neutral") as ChipTone}
                  label={reasonLabel(decision.reason)}
                />
              ) : (
                ""
              )}
            </CardMeta>
          )}
          {identity && !unread ? <CorrectionFiles identity={identity} /> : null}
          {/* A DECISION WITH NO CANDIDATE says so too: the providers offered
              nothing, and the manual search below is the way on (§ 3). */}
          {unread || gone || (identity && !canCorrect(identity)) ? null : decision && decision.candidates.length > 0 ? (
            <Candidates decision={decision} current={identity?.current} />
          ) : held && nothingFound ? (
            <PlexNotFoundBlock folder={folder} held={held} card={heldCard} />
          ) : held && !decision ? (
            <ReleaseCard
              title={held.title}
              year={null}
              meta={Object.entries(held.ids ?? {}).slice(0, 1)
                .map(([provider, identifier]) => `${provider.toUpperCase()} ${identifier}`).join("")}
              confidence={null}
              opts={{ genre: "candidat", poster: heldCard?.poster ?? null }}
            />
          ) : settledHere ? (
            <>
              <DecisionCard decision={settledHere} />
              {settledHere.choice ? (
                <>
                  <p className={ruleNote()}>{t("screens.resolution.settledCorrect")}</p>
                  <div className={sheetActions({ secondary: true })} data-part="sheet/actions">
                    <Opener
                      className={actionButton({ kind: "panelAction" })}
                      data-part="sheet/action"
                      data-mediasheet={settledHere.choice.title}
                      data-provider={settledHere.choice.provider}
                      data-provider-id={String(settledHere.choice.id)}
                      data-kind={asMediaKind(settledHere.kind) ?? undefined}
                      {...sheetLinkAttributes({ [settledHere.choice.provider]: settledHere.choice.id }, asMediaKind(settledHere.kind))}
                    >
                      <Icon paths={icons.eye} />
                      {t("screens.resolution.settledSheet")}
                    </Opener>
                  </div>
                </>
              ) : null}
            </>
          ) : (
            <p className={ruleNote()}>{t(noneWords(corrected === null ? undefined : identity))}</p>
          )}
          {nothingFound || settledHere || unread || gone || (identity && !canCorrect(identity)) ? null : (
            <>
              <div className={emptyNote()} data-part="empty-state">
                <b>{t("screens.resolution.emptyTitle")}</b>
                {t("screens.resolution.emptyBody")}
                <button
                  className={`${actionButton({ kind: "cardFoot" })} mt-5`}
                  data-part="card/foot"
                  data-manual={folder || undefined}
                >
                  {t("screens.resolution.searchManually")}
                </button>
              </div>
              {/* A FILED MEDIUM IS NOT LEFT « TEL QUEL »: nothing was asked of it, and leaving the screen is enough. */}
              {corrected ? null : <div className={sheetActions({ secondary: true })} data-part="sheet/actions">
                <button className={actionButton({ kind: "panelAction" })} data-part="sheet/action"
                  data-leave={folder || undefined} data-staged-medium={medium ?? undefined}>
                  <Icon paths={icons.check} />
                  {t("screens.resolution.leaveAsIs")}
                </button>
                {notMediaMedium === null ? null : (
                  <button
                    className={actionButton({ kind: "panelAction" })}
                    data-part="sheet/action"
                    data-not-media={folder || undefined}
                    data-staged-medium={notMediaMedium}
                  >
                    <Icon paths={icons.folder} />
                    {t("screens.resolution.notMedia")}
                  </button>
                )}
              </div>}
              <div className={guidance()} data-part="guidance">
                <b>{t(corrected ? "screens.resolution.correctTitle" : "screens.resolution.note2Title")}</b>{" "}
                {t(corrected ? "screens.resolution.correctBody" : "screens.resolution.note2Body")}
              </div>
            </>
          )}
          {otherSettled.length > 0 ? (
            <>
              <h2 className={`${sectionHeading()} mt-8`} data-part="heading">
                {t("screens.resolution.settledHeading")}
              </h2>
              <p className={qualityHint()}>{t("screens.resolution.settledHint")}</p>
              {otherSettled.slice(0, 6).map((settled) => (
                <DecisionCard key={settled.folder} decision={settled} />
              ))}
            </>
          ) : (
            ""
          )}
        </div>
      </div>
    </section>
  );
}
