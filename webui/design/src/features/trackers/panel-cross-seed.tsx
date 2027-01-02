// A torrent's cross-seed, tracker by tracker — the block its panel draws (S3).
//
// RE-HOMED FROM THE ROW TO THE PANEL (L16-bis § 1.5): the card is a media card,
// and what a tap on its body raises is where the torrent's detail lives. The
// block is drawn on an ORIGIN entry only; a cross-seed's own entry says whose
// copy it is instead (S4).
//
// ONE ROW PER OTHER ELIGIBLE TRACKER, in the operator's six words, each with the
// date its state was taken and — on a refusal — its reason IN FULL: the sentence
// for its code, the kind of trouble, the candidate on that tracker and the
// source, never the bare code (§ 19 point 1, NE-DOIT-PAS-4). THE ORDER (F64):
// the failures the badge counts first, then the ordinary refusals, then
// « actif », « stoppé », « tracker sans cross-seed », and « sans correspondance »
// / « pas encore cherché » last — within a state, the newest first.
//
// A SECOND ACT BESIDE THE SEARCH (L23 § 2.3): « Créer et publier un torrent »,
// on the pairs nothing already cross-seeds, its origin seeding and its tracker
// accepting uploads. A published pair reads « actif » like a found one, dated
// « publié le »; a refused one « erreur de cross-seed », the tracker's own
// reason said beside the code's sentence — no seventh word (round 11). A DRAFT
// reads « sans correspondance » with its own line: nothing is public, its page
// on the tracker one tap away, in a new tab (K7-G15).
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { Chip } from "../../ui/chip";
import { Switch } from "../../ui/switch";
import type { Schemas } from "../../lib/contract-schemas";
import {
  actionButton, sheetActions, sheetFacts, factActions, factDetail, factList, factName, factRow, factRowBody,
} from "../../ui/variants";
import { useDownloads, useTrackers } from "./queries";
import { useRights } from "../../lib/account";
import type { SwitchWrite } from "./cross-seed-verbs";
import {
  CROSS_SEED_TONE, dateSentence, delayWords, isComplete, isDraft, isFailure, isSearchable, isSeeding, isSwitchedOff,
  isTrackerOff, isUnanswered, isUploadRefused, isUploadable, refusalSaid, stateWord, trackerOffBy, type CrossSeedPair,
  type TrackerOff, type UploadGate,
} from "./cross-seed-state";
import { trackerName } from "../../lib/tracker-name";

// The block this file adds to the panel's map, declared beside what draws it.
declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    crossSeed: {
      /**
       * The origin entry: its hash, its release name, the tracker it runs on (null
       * for none of the configured ones), how much of it is held, and whether the
       * client is seeding it whole.
       */
      origin: { infoHash: string; name: string; tracker: string | null; progress: number; seeding: boolean };
      pairs: CrossSeedPair[];
      titleExcluded: boolean;
    };
    crossSeedSwitch: {
      /** The tracker's configured name. */
      tracker: string;
      /** Its cross-seed, as the summary read answers it. */
      summary: Schemas["TrackerCrossSeed"];
      /** What its switch's write did in this visit, or null when it was not written. */
      switched: SwitchWrite | null;
    };
  }
}

// THE READING ORDER OF THE STATES (F64): a refusal splits in two, counted first.
const RANK: Readonly<Record<CrossSeedPair["state"], number>> = {
  error: 1,
  active: 2,
  stopped: 3,
  trackerWithout: 4,
  noMatch: 5,
  notSearched: 5,
};

/**
 * Where a pair reads in its block: a counted failure before every other state.
 *
 * @param pair The pair.
 * @returns Its rank, smaller first.
 */
function rankOf(pair: CrossSeedPair): number {
  return isFailure(pair) ? 0 : RANK[pair.state];
}

/**
 * The pairs in their reading order.
 *
 * @param pairs The origin's pairs, as the server answered them.
 * @returns A new list, ordered.
 */
export function orderedPairs(pairs: readonly CrossSeedPair[]): CrossSeedPair[] {
  const dated = (pair: CrossSeedPair) => pair.stoppedAt ?? pair.at ?? 0;
  return [...pairs].sort((one, other) => rankOf(one) - rankOf(other) || dated(other) - dated(one));
}

/** What a pair's row reads of its origin and of its tracker's two switches. */
type PairContext = {
  pair: CrossSeedPair;
  origin: PanelBlockMap["crossSeed"]["origin"];
  titleExcluded: boolean;
  /** Who switched the pair's tracker itself off, or null while it is on. */
  trackerOff: TrackerOff | null;
  /** Whether the pair's own tracker carries its cross-seed switch on. */
  trackerEnabled: boolean;
  /** Whether the pair's own tracker carries its « accepte les uploads » switch on. */
  acceptsUploads: boolean;
  /** Whether the engine's own switch is on: off, no search nor publication is offered (M6). */
  engineEnabled: boolean;
};

/**
 * What « Créer et publier un torrent » reads of a pair's context.
 *
 * @param context The pair and what its row reads.
 * @returns The gate.
 */
function gateOf(
  { origin, titleExcluded, trackerOff, trackerEnabled, acceptsUploads, engineEnabled }: PairContext,
): UploadGate {
  return {
    titleExcluded, originSeeding: origin.seeding, trackerOn: trackerOff === null, trackerEnabled, acceptsUploads,
    engineEnabled,
  };
}

/**
 * What a pair offers: to cut it while it runs (round 9 Q5, Q8), to search it or
 * to publish a torrent there where nothing cross-seeds (L23 § 2.3), and to lift
 * its exclusion once excluded (round 9 Q11) — nothing the engine would refuse
 * (§ 17 point 1). A title excluded whole is lifted whole, never pair by pair.
 *
 * @param context The pair, its origin, and its tracker's two switches.
 * @returns The pair's buttons, or nothing.
 */
function PairActs(context: PairContext): ReactElement | null {
  const { pair, origin, titleExcluded, trackerOff, trackerEnabled } = context;
  const { t } = useTranslation();
  const say = (key: string) => t(`screens.crossSeed.panel.${key}`);
  const subject = `${origin.infoHash}:${pair.tracker}`;
  // EVERY ACT HERE IS A WRITE (`trackers.control`), absent without it; what the
  // pair waits on is still said. Publishing a new torrent is its own right
  // (`trackers.upload`, L23 DESIGN § 0.2): one may be held without the other.
  const rights = useRights();
  const control = rights.holds("trackers.control");
  const publish = rights.holds("trackers.upload");
  if (pair.state === "active") {
    if (!control) return null;
    return (
      <span className={factDetail()}><span className={factActions()}>
        <button className={actionButton({ kind: "panelAction", tone: "danger" })} data-part="torrents/cross-seed-cut"
          data-cross-seed-cut={subject}>
          {say("cut")}
        </button>
      </span></span>
    );
  }
  // « CHERCHER UN CROSS-SEED » (OPEN 3 = A): only where the engine would act — a
  // pair with no match, in error, not yet searched or stopped, not excluded, its
  // original complete. A search already asked reads « en file », never « occupé ».
  if (pair.searching) {
    return <span className={factDetail()} data-part="torrents/cross-seed-queued"><b>{say("queued")}</b></span>;
  }
  // AN UPLOAD ASKED reads « en file » too, never « occupé » (DOIT-4), until its outcome arrives.
  if (pair.uploading) {
    return <span className={factDetail()} data-part="torrents/cross-seed-upload-queued"><b>{say("uploadQueued")}</b></span>;
  }
  const searchable = control && isSearchable(
    pair, titleExcluded, isComplete(origin), trackerEnabled, trackerOff === null, context.engineEnabled,
  );
  const uploadable = publish && isUploadable(pair, gateOf(context));
  if (searchable || uploadable) {
    return (
      <span className={factDetail()}><span className={factActions()}>
        {searchable ? (
          <button className={actionButton({ kind: "panelAction", tone: "primary" })} data-part="torrents/cross-seed-search"
            data-cross-seed-search={subject}>
            {say("search")}
          </button>
        ) : null}
        {uploadable ? (
          <button className={actionButton({ kind: "panelAction", tone: "plain" })} data-part="torrents/cross-seed-upload"
            data-cross-seed-upload={subject}>
            {say("upload")}
          </button>
        ) : null}
      </span></span>
    );
  }
  if (!control) return null;
  if (pair.excluded && !titleExcluded) {
    return (
      <span className={factDetail()}><span className={factActions()}>
        <button className={actionButton({ kind: "panelAction", tone: "plain" })} data-part="torrents/cross-seed-exclude"
          data-undo="" data-cross-seed-include={subject}>
          {say("include")}
        </button>
      </span></span>
    );
  }
  return null;
}

/**
 * The two answers to an unanswered publication (O-2 = A), whatever else its row
 * offers: a search, a cut or a lift may have moved the pair since it was sent.
 *
 * @param context The pair and its origin.
 * @returns The two buttons, or nothing.
 */
function PairAnswers({ pair, origin }: PairContext): ReactElement | null {
  const { t } = useTranslation();
  const say = (key: string) => t(`screens.crossSeed.panel.${key}`);
  const subject = `${origin.infoHash}:${pair.tracker}`;
  // ITS ANSWER IS THE SAME RIGHT AS ITS SENDING (K7 DESIGN § 2.11).
  const publish = useRights().holds("trackers.upload");
  if (!publish || !isUnanswered(pair)) return null;
  return (
    <span className={factDetail({ holds: "answers" })}><span className={factActions()}>
      <button className={actionButton({ kind: "panelAction", tone: "plain" })} data-part="torrents/cross-seed-there"
        data-cross-seed-there={subject}>
        {say("settleYes")}
      </button>
      <button className={actionButton({ kind: "panelAction", tone: "plain" })}
        data-part="torrents/cross-seed-not-there" data-cross-seed-not-there={subject}>
        {say("settleNo")}
      </button>
    </span></span>
  );
}

/**
 * A draft's detail and acts, whatever else its row offers: what is true of it
 * while the tracker lists it, with its page and its deletion; what became of it
 * once it does not (K7 DESIGN § 2.13). « Je l'ai publié » stands in both.
 *
 * @param context The pair and its origin.
 * @returns The detail and the acts, or nothing.
 */
function PairDraft({ pair, origin }: PairContext): ReactElement | null {
  const { t } = useTranslation();
  const say = (key: string) => t(`screens.crossSeed.panel.${key}`, { tracker: pair.tracker });
  const subject = `${origin.infoHash}:${pair.tracker}`;
  // ITS ACTS ARE THE SAME RIGHT AS ITS SENDING (K7 DESIGN § 2.11).
  const publish = useRights().holds("trackers.upload");
  if (!isDraft(pair)) return null;
  const missing = pair.publication?.status === "draft_missing";
  // WRITTEN BEFORE « CORRIGER », it may describe the former film, and only the person can keep it off the site.
  const corrected = pair.publication?.correctedSince === true;
  const url = pair.publication?.draftUrl ?? null;
  // A DRAFT THE LIST FOUND BY ITS TITLE ALONE HAS NO RECORDED ID: the service refuses to delete it
  // (`cross_seed.no_draft`), for it may be the person's own. Only the site deletes it.
  const discardable = pair.publication?.discardable === true;
  const plain = actionButton({ kind: "panelAction", tone: "plain" });
  return (
    <>
      {corrected && !missing ? null : (
        <span className={factDetail()} data-part="torrents/cross-seed-draft-detail">
          {say(missing ? "draftQuestion" : "draftDetail")}
        </span>
      )}
      {corrected ? (
        <span className={factDetail()} data-part="torrents/cross-seed-draft-corrected">{say("draftCorrected")}</span>
      ) : null}
      {publish ? (
        <span className={factDetail()}><span className={factActions()}>
          {missing || url === null ? null : (
            <a className={plain} data-part="torrents/cross-seed-draft-see" href={url} target="_blank"
              rel="noopener noreferrer">
              {say("draftSee")}
            </a>
          )}
          <button className={plain} data-part="torrents/cross-seed-draft-published"
            data-cross-seed-draft-published={subject}>
            {say("draftPublished")}
          </button>
          {missing ? (
            <button className={plain} data-part="torrents/cross-seed-draft-gone" data-cross-seed-draft-gone={subject}>
              {say("draftGone")}
            </button>
          ) : !discardable ? null : (
            <button className={actionButton({ kind: "panelAction", tone: "danger" })}
              data-part="torrents/cross-seed-draft-discard" data-cross-seed-draft-discard={subject}>
              {say("draftDiscard")}
            </button>
          )}
        </span></span>
      ) : null}
    </>
  );
}

/**
 * One pair's row.
 *
 * @param context The pair, its origin, and its tracker's two switches.
 * @returns The row.
 */
function PairRow(context: PairContext): ReactElement {
  const { pair, origin, titleExcluded, trackerOff, trackerEnabled } = context;
  const { t } = useTranslation();
  const say = (key: string, values: Record<string, string> = {}) => t(`screens.crossSeed.panel.${key}`, values);
  const date = dateSentence(pair);
  const refusal = pair.state === "error" && pair.reason !== null ? refusalSaid({ ...pair, reason: pair.reason }) : null;
  return (
    <li className={factRow()} data-part="torrents/cross-seed-row" data-tracker={pair.tracker} data-state={pair.state}
      data-failure={String(isFailure(pair))} data-excluded={String(pair.excluded)}>
      <div className={factRowBody()}>
        <span className={factName()}>{trackerName(pair.tracker)}</span>
        <span data-part="torrents/cross-seed-state" data-state={pair.state}>
          <Chip tone={CROSS_SEED_TONE[pair.state]} label={stateWord(pair.state)} />
        </span>
        {date === null ? null : <span className={factDetail()} data-part="torrents/cross-seed-date">{date}</span>}
        {refusal !== null ? (
          <span className={factDetail()} data-part="torrents/cross-seed-reason" data-reason={pair.reason}>
            <b>{refusal.family}</b> — {refusal.sentence}
            <br />
            {pair.candidate === null || pair.via === "upload" ? null : (
              <>{say("candidate", { name: pair.candidate, tracker: pair.tracker })}<br /></>
            )}
            {pair.trackerReason === null ? null : (
              <><span data-part="torrents/cross-seed-tracker-reason">
                {say("trackerReason", { tracker: pair.tracker, reason: pair.trackerReason })}
              </span><br /></>
            )}
            {origin.tracker === null
              ? say("sourceAlone", { name: origin.name })
              : say("source", { name: origin.name, tracker: origin.tracker })}
          </span>
        ) : null}
        {pair.state === "notSearched" && pair.waitReason !== null ? (
          <span className={factDetail()} data-part="torrents/cross-seed-wait">
            {say("wait", { reason: t(`screens.crossSeed.waits.${pair.waitReason}`) })}
          </span>
        ) : trackerOff !== null && isTrackerOff(pair, titleExcluded, isComplete(origin), false) ? (
          // THE TRACKER ITSELF OFF OR DOWN (§ 17 point 1): neither act, and the true reason, before any switch's.
          <span className={factDetail()} data-part="torrents/cross-seed-tracker-off" data-by={trackerOff}>
            {say("wait", { reason: t(`screens.crossSeed.waits.${trackerOff === "failure" ? "trackerDown" : "trackerOff"}`) })}
          </span>
        ) : isSwitchedOff(pair, titleExcluded, isComplete(origin), trackerEnabled, trackerOff === null) ? (
          <span className={factDetail()} data-part="torrents/cross-seed-wait">
            {say("wait", { reason: t("screens.crossSeed.waits.switchOff") })}
          </span>
        ) : null}
        {isUploadRefused(pair, gateOf(context)) ? (
          <span className={factDetail()} data-part="torrents/cross-seed-upload-off">{say("uploadOff", { tracker: pair.tracker })}</span>
        ) : null}
        {pair.excluded ? (
          <span className={factDetail()} data-part="torrents/cross-seed-excluded">{say("excluded")}</span>
        ) : null}
        {pair.publication?.correctedSince === true && !isDraft(pair) ? (
          // NOTHING IS SENT TO THE TRACKER: the page is the person's, on its own site.
          <span className={factDetail()} data-part="torrents/cross-seed-publication-corrected">
            {say("publicationCorrected", { tracker: trackerName(pair.tracker) })}
          </span>
        ) : null}
        <PairDraft {...context} />
        <PairActs {...context} />
        <PairAnswers {...context} />
      </div>
    </li>
  );
}

/**
 * The block.
 *
 * @param props.block The origin, its pairs, and whether its title is excluded.
 * @returns The block.
 */
function CrossSeedBlock({ block: posed }: { block: { type: "crossSeed" } & PanelBlockMap["crossSeed"] }): ReactElement {
  const { t } = useTranslation();
  // THE BLOCK READS THE CACHE ITSELF: a panel draws what it read at open, and a
  // pair moved by an event, a search or a cut is drawn again in the render that
  // follows — never a stale « en file » (F59). The descriptor's pairs stand in
  // until the read is held.
  const downloads = useDownloads().data;
  const entry = downloads?.downloads.find((one) => one.infoHash === posed.origin.infoHash);
  const rights = useRights();
  const control = rights.holds("trackers.control");
  const publishes = rights.holds("trackers.upload");
  const held = entry?.crossSeed;
  const quota = downloads?.crossSeedQuota;
  // THE PAIR'S OWN TRACKER SWITCH (§ 17 point 1): the same `/api/v1/trackers` read
  // the page already holds (R-L17-k), never a second operation for this block.
  const trackers = useTrackers().data;
  // THE TRACKER ITSELF (§ 17 point 1): off by the operator or down, nothing is searched nor published there.
  const offOf = (tracker: string) => trackerOffBy(trackers?.find((one) => one.name === tracker));
  const enabledOf = (tracker: string) => trackers?.find((one) => one.name === tracker)?.crossSeed.enabled ?? true;
  // « ACCEPTE LES UPLOADS » (round 11 OPEN 2 = B): unread, nothing is offered it might withdraw.
  const acceptsOf = (tracker: string) => trackers?.find((one) => one.name === tracker)?.crossSeed.acceptsUploads ?? false;
  // THE ENGINE'S OWN SWITCH, one fact every tracker's summary carries.
  const engineEnabled = !trackers?.some((one) => !one.crossSeed.engineEnabled);
  const block = held && entry
    ? {
      ...posed, origin: { ...posed.origin, progress: entry.progress, seeding: isSeeding(entry) }, pairs: held.pairs,
      titleExcluded: held.titleExcluded,
    }
    : posed;
  const say = (key: string) => t(`screens.crossSeed.panel.${key}`);
  return (
    <section data-part="torrents/cross-seed" data-entry={block.origin.infoHash}
      data-title-excluded={String(block.titleExcluded)}>
      <p className={factDetail()}><b>{say("lead")}</b></p>
      {engineEnabled ? null : (
        // WHY NO PAIR OFFERS A SEARCH (§ 17 point 1), in the sentence the tracker's panel says it in.
        <p className={factDetail()} data-part="torrents/cross-seed-engine-off">{t("screens.crossSeed.switch.engineOff")}</p>
      )}
      {engineEnabled || !publishes ? null : (
        <p className={factDetail()} data-part="torrents/cross-seed-upload-engine-off">{say("uploadEngineOff")}</p>
      )}
      {block.titleExcluded ? (
        <p className={factDetail()} data-part="torrents/cross-seed-title-excluded">{say("titleExcluded")}</p>
      ) : null}
      {block.pairs.length === 0 ? (
        <p className={factDetail()} data-part="torrents/cross-seed-none">{say("none")}</p>
      ) : (
        <ol className={factList()}>
          {orderedPairs(block.pairs).map((pair) => (
            <PairRow
              key={pair.tracker} pair={pair} origin={block.origin} titleExcluded={block.titleExcluded}
              trackerOff={offOf(pair.tracker)} trackerEnabled={enabledOf(pair.tracker)}
              acceptsUploads={acceptsOf(pair.tracker)} engineEnabled={engineEnabled}
            />
          ))}
        </ol>
      )}
      {/* THE ENGINE'S OWN BOUNDS, shown and never set here (F45: no 3-day window on a hand search). */}
      {quota === undefined ? null : (
        <p className={factDetail()} data-part="torrents/cross-seed-quota" data-used={quota.used} data-per-day={quota.perDay}>
          {t("screens.crossSeed.panel.quota", {
            used: quota.used, perDay: quota.perDay, delay: delayWords(quota.delaySeconds),
          })}
        </p>
      )}
      {/* THE TITLE AS A WHOLE, on the origin, never on one tracker's line (round 9 Q11) —
          a write (`trackers.control`), absent without it. */}
      {control ? <div className={sheetActions()}>
        <button className={actionButton({ kind: "panelAction", tone: block.titleExcluded ? "plain" : "danger" })}
          data-part="torrents/cross-seed-exclude" data-whole=""
          {...(block.titleExcluded
            ? { "data-undo": "", "data-cross-seed-include-title": block.origin.infoHash }
            : { "data-cross-seed-exclude-title": block.origin.infoHash })}>
          {say(block.titleExcluded ? "includeTitle" : "excludeTitle")}
        </button>
      </div> : null}
    </section>
  );
}

/**
 * A tracker's cross-seed switch, in its panel (S2): its state in words and the
 * control that flips it — the SAME setting Réglages draws, one write, two doors.
 * THE ENGINE OFF IS A SEPARATE FACT, said above and never hiding the tracker's
 * own switch (M6). Its « accepte les uploads » switch below it, the same way
 * (L23, round 11 OPEN 2 = B).
 *
 * @param props.block The tracker, its summary, and whether its switch moved in this visit.
 * @returns The block.
 */
function CrossSeedSwitchBlock({ block: posed }: { block: { type: "crossSeedSwitch" } & PanelBlockMap["crossSeedSwitch"] }): ReactElement {
  const { t } = useTranslation();
  // THE SUMMARY READ ITSELF, so the switch moves in the render the write's answer lands in.
  const tracker = useTrackers().data?.find((one) => one.name === posed.tracker);
  const summary = tracker?.crossSeed;
  const block = summary ? { ...posed, summary } : posed;
  const say = (key: string, values: Record<string, string> = {}) => t(`screens.crossSeed.switch.${key}`, values);
  const on = block.summary.enabled;
  const accepts = block.summary.acceptsUploads;
  // NO SWITCH FOR A TRACKER THE ENGINE HAS NO CLIENT FOR: its block does nothing, so either switch would
  // write a setting that changes nothing (preprod reading, 2026-12-26). The state is still said.
  const control = useRights().holds("trackers.control") && tracker?.disabled?.by !== "noClient";
  // THE DETAIL SAYS WHAT IS TRUE: the engine off, the tracker on searches nothing
  // (M6, as the roster's line says it); the running ones cut, they no longer continue.
  // NOTHING RUNS: a page loaded anew knows no stop of this visit, and must not say ones stopped still continue.
  const detail = on
    ? (block.summary.engineEnabled ? "onDetail" : "onEngineOffDetail")
    : block.switched === "offStopped" ? "offStoppedDetail" : block.summary.active === 0 ? "offNoneDetail" : "offDetail";
  return (
    // ITS OWN SPACE BELOW, as a facts block takes: the note that follows has none above.
    <section className={sheetFacts()} data-part="tracker/cross-seed" data-tracker={block.tracker}>
      {block.summary.engineEnabled ? null : (
        <p className={factDetail()} data-part="tracker/cross-seed-engine-off"><b>{say("engineOff")}</b></p>
      )}
      <ol className={factList()}>
        <li className={factRow({ withControl: true })}>
          <div className={factRowBody()}>
            <span className={factName()} data-part="tracker/cross-seed-state" data-on={String(on)}>
              {say(on ? "on" : "off")}
            </span>
            <span className={factDetail()} data-part="tracker/cross-seed-detail">{say(detail)}</span>
          </div>
          {/* THE SWITCH IS A WRITE (`trackers.control`): the block still says its state. */}
          {control ? <Switch checked={on} label={say("label", { tracker: block.tracker })}
            data-part="tracker/cross-seed-switch" data-cross-seed-switch={block.tracker} /> : null}
        </li>
        {/* « ACCEPTE LES UPLOADS », DISTINCT FROM THE CROSS-SEED (round 11 OPEN 2 = B): the
            same setting Réglages draws, one write, two doors. Off, it cuts nothing published. */}
        <li className={factRow({ withControl: true })} data-part="tracker/uploads" data-on={String(accepts)}>
          <div className={factRowBody()}>
            <span className={factName()} data-part="tracker/uploads-state">{say(accepts ? "uploadsOn" : "uploadsOff")}</span>
            <span className={factDetail()} data-part="tracker/uploads-detail">
              {say(accepts ? "uploadsOnDetail" : "uploadsOffDetail")}
            </span>
          </div>
          {/* A WRITE TOO (`trackers.control`), as the cross-seed switch above. */}
          {control ? <Switch checked={accepts} label={say("uploadsLabel", { tracker: block.tracker })}
            data-part="tracker/uploads-switch" data-uploads-switch={block.tracker} /> : null}
        </li>
      </ol>
      {block.switched !== null ? (
        <p className={factDetail()} data-part="tracker/cross-seed-next-pass">{say("nextPass")}</p>
      ) : null}
    </section>
  );
}

// Declared to the registry as this module evaluates: the torrent's panel and the tracker's import it.
registerBlock("crossSeed", (block) => <CrossSeedBlock block={block} />);
registerBlock("crossSeedSwitch", (block) => <CrossSeedSwitchBlock block={block} />);
