// A settled decision, read on its medium (L24 S1, OPEN 1 = C).
//
// ONE BLOCK, TWO SHEETS: the journey sheet draws it while the medium is in
// Acquisition, the Médiathèque sheet once it is shelved — the same component
// and the same derivation, so the two can never say it differently (§ 13).
// There is no list of decisions anywhere: a decision is read on the medium it
// was about.
//
// It says what was chosen, among how many candidates, by whom — the operator,
// by a pick or a manual search, or the engine, alone — and when. A decision
// left as it was, or superseded since, says its own sentence in the choice's
// place. While a decision is PENDING nothing is drawn: the medium is an
// « À traiter » card and its card opens the arbitration.
import { useTranslation } from "react-i18next";
import { dayStampOf } from "../../lib/clock";
import { registerBlock } from "../../ui/panel/contract";
import { actionButton, factsPanel, keyValueRow, ruleNote, sheetActions, sheetFacts, sectionHeading } from "../../ui/variants";
import { Icon } from "../../ui/icon";
import { unreadOf } from "../../lib/unread";
import { SkeletonLine, SurfaceUnread } from "../../ui/state-surfaces";
import { Opener } from "../../ui/opener";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useRights } from "../../lib/account";
import { sheetLinkAttributes } from "../../lib/held-identity";
import { DECISIONS_RIGHTS, useDecisions, useDecisionsAwaited, type Decisions } from "./decision-queries";
import { standingOf, useFollowedCorrection, type FollowedCorrection } from "./followed-correction";
import { decisionHeadingPlace } from "./variants";
import { choiceWords, decisionState, decisionStateDetail, viaLabel } from "./decision-vocabulary";
import type { SettledDecision } from "./types";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    decision: {
      subject: string; journeyId?: string | null; mediaId?: string | null;
      ids?: Record<string, string | number>; kind?: string | null;
    };
  }
}

/**
 * A medium, as the block finds its decision: its title, and its provider ids when known, with the kind they are of
 * (null while nothing says it).
 */
export type DecisionSubject = {
  title: string;
  ids?: Record<string, string | number | null | undefined>;
  kind?: string | null;
  /** Whether the library holds it; left out while nothing says it. */
  owned?: boolean;
  /** Whether the read that says it is still out. */
  unread?: boolean;
  /** The staged folder, the journey or the path it stands at, where it has one. */
  mediaId?: string | null;
  journeyId?: string | null;
  folder?: string;
};

/**
 * Whether a decision is of the very folder or journey a medium stands at: an identity, where its title is none.
 *
 * @param decision The decision.
 * @param subject The medium.
 * @returns True when one of its ids names it.
 */
const standsAt = (
  decision: { mediaId: string | null; journeyId?: string | null; folder: string }, subject: DecisionSubject,
): boolean =>
  (subject.mediaId != null && decision.mediaId === subject.mediaId) ||
  (subject.journeyId != null && decision.journeyId === subject.journeyId) ||
  (subject.folder !== undefined && decision.folder === subject.folder);

/** The states of a decision the server opens again: one another replaced is not. */
const REOPENABLE = new Set<string>(["resolved", "dismissed"]);

/**
 * Whether « Corriger » can do something: a medium in the staging or in the library, whose decision can be opened again.
 *
 * A DELETED MEDIUM KEEPS ITS DECISION, which tells what it was; its folder is gone, and there is nothing to correct.
 *
 * @param decision The medium's settled decision.
 * @param subject The medium.
 * @returns True when the act is offered.
 */
function correctable(decision: SettledDecision, subject: DecisionSubject): boolean {
  return REOPENABLE.has(decision.state) && (decision.mediaId != null || subject.owned !== false);
}

/**
 * The provider ids a medium is known by.
 *
 * @param subject The medium.
 * @returns Its `[provider, id]` pairs, the empty ones left out.
 */
const namesOf = (subject: DecisionSubject) =>
  Object.entries(subject.ids ?? {}).filter(([, id]) => id !== null && id !== undefined && id !== "");

/**
 * The medium's latest settled decision, or none — nothing while one is pending.
 *
 * THE ONE DERIVATION both sheets read. A decision is the medium's when its
 * choice names one of the medium's provider ids under its kind (TMDB numbers films
 * and shows apart), or when it stands at the medium's very folder or journey.
 * The settled list is newest first, so the first match is the latest.
 *
 * A CHOICE NOT APPLIED IS NOT WHAT ITS FOLDER IS (`heldAs`): the decision stays on the
 * medium the folder is held as, whose sheet corrects it again, and is never the chosen
 * medium's, whose sheet would open another medium's folder.
 *
 * @param decisions The decisions read, both lists.
 * @param subject The medium.
 * @returns The decision, or null.
 */
export function settledDecisionOf(decisions: Decisions | undefined, subject: DecisionSubject): SettledDecision | null {
  if (decisions === undefined) return null;
  const known = namesOf(subject);
  // WHERE NOTHING ELSE NAMES IT, a question still asked of its folder hides what was settled of it.
  if (known.length === 0 && decisions.pending.some((pending) => standsAt(pending, subject))) return null;
  const byId = (decision: SettledDecision) => {
    const named = decision.heldAs === undefined ? decision.choice : decision.heldAs;
    return named != null && decision.kind === subject.kind &&
      known.some(([provider, id]) => provider === named.provider && String(id) === String(named.id));
  };
  return decisions.settled.find(byId) ?? decisions.settled.find((decision) => standsAt(decision, subject)) ?? null;
}

/** The providers a medium of the library is named at, the first that names it wins. */
const PROVIDERS = ["tvdb", "tmdb", "imdb"];

/**
 * What names a medium the library holds, for the correction of its folders, whatever was decided of it.
 *
 * A QUESTION THAT WAITS HIDES NOTHING: told by its title alone, it may be another medium's (a remake, a film and a
 * show), and one asked of this very folder is answered by the choice made here.
 *
 * @param subject The medium.
 * @returns `kind:provider:id`; null for a medium the library does not hold, or that its number does not name.
 */
export function sheetMedium(subject: DecisionSubject): string | null {
  if (subject.owned !== true || (subject.kind !== "movie" && subject.kind !== "show")) return null;
  const known = new Map(namesOf(subject));
  const provider = PROVIDERS.find((one) => known.has(one));
  return provider === undefined ? null : `${subject.kind}:${provider}:${known.get(provider)}`;
}

/** « Corriger » on a medium the library holds: it opens the screen its folders are corrected on, and writes nothing. */
function CorrectMedium({ medium }: { medium: string }) {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <button className={actionButton({ kind: "panelAction" })} data-part="decision/correct" data-library-correct={medium}>
      <Icon paths={icons.search} />
      {t("surfaces.decision.correct")}
    </button>
  );
}

/** The place of « Corriger », as high as it. */
function CorrectAwaited() {
  return (
    <button className={actionButton({ kind: "panelAction" })} data-part="decision/correct-awaited" disabled>
      <SkeletonLine width="half" />
    </button>
  );
}

/** The captions of the rows a decision is told in: its choice, among how many, by whom and when. */
const CAPTIONS = ["chosen", "among", "by", "when"] as const;

/**
 * The place of a decision still being read: its heading, its rows and its act, each as high as what comes.
 *
 * @param props.act Whether the reader is offered « Corriger ».
 * @param props.facts Whether the reader is told how the medium was identified.
 * @returns The place.
 */
function DecisionAwaited({ act, facts }: { act: boolean; facts: boolean }) {
  const { t } = useTranslation();
  return (
    <section data-part="decision/awaited" aria-busy="true">
      <h2 className={`${sectionHeading()} ${decisionHeadingPlace()}`} data-part="heading">{t("surfaces.decision.heading")}</h2>
      {facts ? <div className={`${factsPanel()} ${sheetFacts()}`} data-part="panel">
        {CAPTIONS.map((caption) => (
          <div key={caption} className={keyValueRow()} data-part="key-value">
            <span>{t(`surfaces.decision.${caption}`)}</span>
            <span><SkeletonLine width="half" /></span>
          </div>
        ))}
      </div> : null}
      {act ? <div className={sheetActions()}><CorrectAwaited /></div> : null}
    </section>
  );
}

/**
 * A choice this page has just made of the medium's folder, the server not having answered yet: what it was said to be,
 * and that it is under way.
 *
 * @param props.title The title chosen.
 * @returns The block.
 */
function CorrectionTaken({ title }: { title: string }) {
  const { t } = useTranslation();
  return (
    <section data-part="decision/taken" aria-live="polite">
      <h2 className={`${sectionHeading()} ${decisionHeadingPlace()}`} data-part="heading">{t("surfaces.decision.heading")}</h2>
      <div className={`${factsPanel()} ${sheetFacts()}`} data-part="panel">
        <div className={keyValueRow()} data-part="key-value" data-decision-part="choice">
          <span>{t("surfaces.decision.chosen")}</span>
          <span>{title}</span>
        </div>
        <p className={ruleNote()} data-decision-part="applying">{t("surfaces.decision.applying")}</p>
      </div>
    </section>
  );
}

/**
 * A correction made from this page and applied: the folder has left the medium of this sheet, for the one it leads to.
 *
 * @param props.chosen The medium the folder is now.
 * @returns The block.
 */
function CorrectionApplied({ chosen }: { chosen: FollowedCorrection["chosen"] }) {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <section data-part="decision/applied" aria-live="polite">
      <h2 className={`${sectionHeading()} ${decisionHeadingPlace()}`} data-part="heading">{t("surfaces.decision.heading")}</h2>
      <p className={ruleNote()}>{t("surfaces.decision.applied", { title: chosen.title })}</p>
      <div className={sheetActions()}>
        <Opener
          className={actionButton({ kind: "panelAction" })}
          data-part="decision/new-sheet"
          data-mediasheet={chosen.title}
          {...sheetLinkAttributes({ [chosen.provider]: chosen.id }, chosen.kind)}
        >
          <Icon paths={icons.eye} />
          {t("surfaces.decision.newSheet")}
        </Opener>
      </div>
    </section>
  );
}

/**
 * The block: a medium's settled decision, its place while it is read, or nothing.
 *
 * ITS PLACE IS KEPT for a medium the library holds: coming late, it pushed the sheet's buttons down under the finger
 * (dev, 2026-12-29).
 *
 * @param props.subject The medium.
 * A MEDIUM THE LIBRARY HOLDS WITH NO DECISION, filed by an earlier version or put there by hand, is told so and can be
 * corrected all the same: its sheet said to correct it and offered no way to.
 *
 * @returns The block, or null when the medium has no settled decision and is not the library's; what could not be read,
 *     with the way to read it again, when the decisions' read failed.
 */
export function DecisionBlock({ subject }: { subject: DecisionSubject }) {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const read = useDecisions();
  const { data } = read;
  const awaitedRead = useDecisionsAwaited();
  // « CORRIGER » DECIDES FOR THE PIPELINE: absent, not refused, without the right (§ 17).
  const rights = useRights();
  const correctOffered = rights.holds("pipeline.control");
  // HOW IT WAS IDENTIFIED IS ADVANCED INFORMATION, under its own right (operator, 2027-01-01): without it, the act alone
  // for who may correct, and nothing for the others.
  const told = rights.holds("library.details");
  const followed = useFollowedCorrection(subject.kind, namesOf(subject));
  const standing = followed === null || data === undefined ? null : standingOf(followed, data, read.dataUpdatedAt);
  const decision = standing?.decision ?? settledDecisionOf(data, subject);
  // NOT SERVED TO THIS ACCOUNT, whatever it may correct: nothing to read again, and nothing said to be missing.
  const served = !rights.known || rights.holdsAny(DECISIONS_RIGHTS);
  if (!told && !correctOffered) return null;
  if (served && awaitedRead && subject.owned === true) return <DecisionAwaited act={correctOffered} facts={told} />;
  const medium = correctOffered ? sheetMedium(subject) : null;
  // NOT READ IS NOT « NONE »: there may be one. Said of what the library may hold, « Corriger » kept, which needs none of
  // them.
  const unread = unreadOf(read);
  if (served && unread !== null && subject.owned !== false) return (
    <section data-part="decision/unread">
      <h2 className={`${sectionHeading()} ${decisionHeadingPlace()}`} data-part="heading">{t("surfaces.decision.heading")}</h2>
      <SurfaceUnread subject={t("surfaces.decision.subject")} unread={unread} />
      {medium !== null ? <div className={sheetActions()}><CorrectMedium medium={medium} /></div>
        : correctOffered && subject.unread === true ? <div className={sheetActions()}><CorrectAwaited /></div> : null}
    </section>
  );
  // WHAT A TAP OF THIS PAGE BEGAN on this medium comes before what the decisions say of it: the one it settled is the
  // chosen medium's, and what was decided here before is no longer what the folder is.
  if (served && standing !== null && followed !== null) {
    if (standing.state === "applied") return <CorrectionApplied chosen={followed.chosen} />;
    if (standing.decision === null) return <CorrectionTaken title={followed.chosen.title} />;
  }
  if (decision === null) return medium === null ? null : (
    <section data-part="decision/none">
      <h2 className={`${sectionHeading()} ${decisionHeadingPlace()}`} data-part="heading">{t("surfaces.decision.heading")}</h2>
      <p className={ruleNote()}>{t(served ? "surfaces.decision.none" : "surfaces.decision.notYours")}</p>
      <div className={sheetActions()}><CorrectMedium medium={medium} /></div>
    </section>
  );
  // NEVER SHOWN THEN TAKEN AWAY: what is not in the staging is corrected where the library holds it, known once read.
  const awaited = correctOffered && subject.unread === true && subject.owned === undefined && decision.mediaId == null &&
    correctable(decision, subject);
  // A HEADING OVER NOTHING is not drawn: neither the facts nor an act.
  if (!told && !awaited && !(medium !== null && decision.mediaId == null) && !correctable(decision, subject)) return null;
  const state = decisionState(decision.state);
  const rows: [string, string, string][] = [
    decision.state === "resolved" && decision.choice
      ? ["choice", t("surfaces.decision.chosen"),
         choiceWords(decision.choice, namesOf(subject).length > 0 && decision.heldAs === undefined ? subject.title : undefined)]
      : ["state", t("surfaces.decision.state"), state?.[1] ?? decision.state],
    ["count", t("surfaces.decision.among"), t("surfaces.decision.candidates", { count: decision.candidates.length })],
    ["author", t("surfaces.decision.by"),
     decision.settledBy === "engine"
       ? t("surfaces.decision.byEngine")
       : decision.choice
         ? t("surfaces.decision.byOperator", { via: viaLabel(decision.choice.via) })
         : t("surfaces.decision.byOperatorAlone")],
    ["when", t("surfaces.decision.when"), dayStampOf(decision.at)],
  ];
  return (
    <section data-part="decision" data-decision-id={decision.id} data-settled-by={decision.settledBy}>
      <h2 className={`${sectionHeading()} ${decisionHeadingPlace()}`} data-part="heading">{t("surfaces.decision.heading")}</h2>
      {told ? <div className={`${factsPanel()} ${sheetFacts()}`} data-part="panel">
        {rows.map(([part, caption, value]) => (
          <div key={part} className={keyValueRow()} data-part="key-value" data-decision-part={part}>
            <span>{caption}</span>
            <span>{value}</span>
          </div>
        ))}
        {decision.heldAs === undefined ? null : decision.applying === true ? (
          <p className={ruleNote()} data-decision-part="applying">{t("surfaces.decision.applying")}</p>
        ) : (
          <p className={ruleNote()} data-decision-part="not-applied">{t("surfaces.decision.notApplied")}</p>
        )}
        {decision.state === "resolved" ? null : (
          <p className={ruleNote()} data-decision-part="sentence">
            {decisionStateDetail(decision.state)}
          </p>
        )}
      </div> : null}
      {/* « CORRIGER », the block's one act (S5): its verb creates or re-opens
          the decision, then opens the candidates screen. */}
      {awaited ? <div className={sheetActions()}><CorrectAwaited /></div>
        : medium !== null && decision.mediaId == null ? <div className={sheetActions()}><CorrectMedium medium={medium} /></div>
        : correctOffered && correctable(decision, subject) ? <div className={sheetActions()}>
        <button
          className={actionButton({ kind: "panelAction" })}
          data-part="decision/correct"
          data-decision-correct={decision.id}
        >
          <Icon paths={icons.search} />
          {t("surfaces.decision.correct")}
        </button>
      </div> : null}
    </section>
  );
}

registerBlock("decision", (block) => <DecisionBlock subject={{
  title: block.subject, journeyId: block.journeyId, mediaId: block.mediaId, ids: block.ids, kind: block.kind,
}} />);
