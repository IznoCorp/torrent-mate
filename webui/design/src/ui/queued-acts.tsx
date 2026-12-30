// THE ACTS THAT WAIT THEIR TURN, where they were asked and in Système (product-intent § 6: « jamais occupé »).
//
// One drawing for the four places: a line per act with its state, why it waits or what became of it, and
// « Annuler » while it can still be taken back. Nothing is drawn when there is nothing to say.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { pageNow } from "../lib/clock";
import { actState, isCutShort, isOpenAct, lineWords, useQueuedActs, type ActState, type ActVerb, type QueuedAct } from "../lib/queued-acts";
import { unreadOf } from "../lib/unread";
import { Chip } from "./chip";
import { SurfaceUnread } from "./state-surfaces";
import {
  actionButton, body, factActions, factDetail, factList, factName, factRow, factRowBody, factValue, sectionHeading, type ChipTone,
} from "./variants";
import { guidance as guidanceText } from "./variants/layout";
import { marksUnbroken } from "../lib/unbroken";

/** The tone of each state. */
const TONES: Record<ActState, ChipTone> = {
  queued: "info", running: "info", done: "success", kept: "warning", refused: "danger", interrupted: "danger",
};

/** How long an act that ended without being done stays where it was asked; Système keeps every end a day. */
const SHOWN_WHERE_ASKED_MILLISECONDS = 60 * 60_000;

/** What a place shows of the queue. */
type Place = {
  /** The acts asked there; every one when absent. */
  verbs?: readonly ActVerb[];
  /** The library medium a sheet is about, by its provider ids: only its own acts. */
  of?: Record<string, string | number>;
  /** The entries the quarantine still lists: the end of an act on one that is gone goes with it. */
  entries?: readonly string[];
  /** « day »: every end the server still lists; otherwise the recent ends that need the reader's eye. */
  ended?: "day";
};

/**
 * Whether a place shows an act.
 *
 * @param act The act.
 * @param place The place.
 * @returns True when it was asked there, and is open or its end is still to be read there.
 */
export function showsAct(act: QueuedAct, { verbs, of, entries, ended }: Place): boolean {
  if (verbs !== undefined && !verbs.includes(act.verb)) return false;
  if (of !== undefined && (act.ref === null || String(of[act.ref.provider] ?? "") !== act.ref.providerId)) return false;
  if (isOpenAct(act) || ended === "day") return true;
  if (entries !== undefined && act.entry !== null && !entries.includes(act.entry)) return false;
  // LEFT TO FINISH: it stays beside « Supprimer » for as long as the server lists it.
  if (isCutShort(act)) return true;
  if (actState(act) === "done" || act.settledAt === null) return false;
  return pageNow().getTime() - act.settledAt * 1000 < SHOWN_WHERE_ASKED_MILLISECONDS;
}

/**
 * The acts of one place, or nothing.
 *
 * @param props The place; `heading` and `guidance` draw the section's own title and note; `standsAlone` gives the
 *     list the page's margins, where no body holds it.
 * @returns The list; what says that the acts could not be read, wherever it stands: nothing drawn says that none waits.
 */
export function QueuedActs({
  heading = false, guidance = false, standsAlone = false, ...place
}: Place & { heading?: boolean; guidance?: boolean; standsAlone?: boolean }): ReactElement | null {
  const { t } = useTranslation();
  const queue = useQueuedActs();
  const unread = unreadOf(queue);
  const acts = (queue.data?.acts ?? []).filter((act) => showsAct(act, place));
  if (unread === null && acts.length === 0) return null;
  const list = unread !== null ? <SurfaceUnread subject={t("acts.subject")} unread={unread} /> : (
    <ol className={factList()} data-part="queued-acts" aria-label={t("acts.heading")}>
      {acts.map((act) => {
        const state = actState(act);
        return (
          <li className={factRow()} data-part="queued-acts/act" data-act-state={state} key={act.uid}>
            <div className={factRowBody()}>
              <span className={factName({ wraps: true })}>{marksUnbroken(act.title)}</span>
              <span className={factValue()}><Chip tone={TONES[state]} label={t(`acts.state.${state}`)} /></span>
              <span className={factDetail()}>{lineWords(act)}</span>
              {/* TWO ACCOUNTS MAY ASK THE SAME ACT: the line that is not the reader's own says so, before « Annuler ». */}
              {act.mine ? null : <span className={factDetail()} data-part="queued-acts/by-another">{t("acts.byAnother")}</span>}
              {act.cancellable ? (
                <div className={factDetail()}>
                  <div className={factActions()}>
                    <button type="button" className={actionButton({ kind: "panelAction", tone: "plain" })}
                      data-queued-act-cancel={act.uid} aria-label={t(act.mine ? "acts.cancelLabel" : "acts.cancelLabelOther", { title: act.title })}>
                      {t("acts.cancel")}
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
  return (
    <>
      {heading ? <h2 className={sectionHeading()} data-part="heading">{t("acts.heading")}</h2> : null}
      {guidance && unread === null ? <div className={guidanceText()} data-part="guidance">{t("acts.guidance")}</div> : null}
      {standsAlone ? <div className={body()}>{list}</div> : list}
    </>
  );
}
