// A tracker's panel — what a tap on a roster row raises.
//
// THE PANEL'S GENERIC BLOCKS ONLY: the tracker's facts, its policy, its broken
// obligations, its torrents. The policy rows are the SAME settings Réglages
// draws, and a tap raises that setting's own panel — one write, whichever door.
// The activation switch is NOT here: it stays on the row, where a finger reaches
// it without opening anything.
//
// ITS ADDRESS NAMES THE TRACKER (`?panel=tracker:<name>`), as a torrent's does: a reload shut it, and only its
// torrents' panels came back (preprod reading, 2026-12-27).
import { accountQuery, heldRights } from "../../lib/account";
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { icons, panel } from "../../lib/shell-doors";
import { read, sharedQueryClient } from "../../lib/query-client";
import { registerProducer, type Action, type FactLine, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { written } from "../../lib/byte-size";
import { settingInWords, withoutValue } from "../../lib/setting-words";
import { dayOf, volumeOf } from "./format";
import { ratioOf } from "../../lib/tracker-figures";
import { momentOf } from "../../lib/clock";
import { pointsFacts, readAtLabel } from "./points";
import { trackerName } from "../../lib/tracker-name";
import { type Setting, type Tracker } from "./queries";
import { failureSentence, noClientSentence, ratioReasonWords } from "./trackers-tab";
import { activationOf, awaitingRestartWords, isOn, savedAwaitingRestart } from "./activation";
import { switchedThisVisit } from "./cross-seed-verbs";
// What this environment took from the tracker, a block that reads it itself.
import "./panel-ratio-measures";
import "./panel-cross-seed";
import "./panel-ledger";
import { SETTINGS_KEY, TRACKERS_KEY } from "../../lib/query-keys";

// THE POLICY IS THE TRACKER'S ECONOMY BLOCK: the floor, the seed time and the
// alert threshold, in that order.
const POLICY_FIELDS = [
  { field: "min_ratio", label: "screens.trackers.minRatio" },
  { field: "min_seed_time", label: "screens.trackers.minSeedTime" },
  { field: "alert_threshold", label: "screens.trackers.alertThreshold" },
] as const;

/** Whether a read of the catalogue is being waited on for this panel. */
let watching = false;

/**
 * Asks for the catalogue, and has the open panel drawn again once it answers —
 * or once it fails, which the panel then says.
 */
function watchCatalogue(): void {
  if (watching) return;
  watching = true;
  void sharedQueryClient
    ?.fetchQuery({ queryKey: SETTINGS_KEY, queryFn: async () => read<Schemas["SettingsTopic"][]>(SETTINGS_KEY[0]) })
    .catch(() => undefined)
    .finally(() => {
      watching = false;
      panel.redraw();
    });
}

/**
 * What the policy's note says: its guidance, that none is set, that its read is
 * under way, or that it failed — a wait and a failure are never « no policy ».
 *
 * @param catalogue The catalogue, when it is held.
 * @param rows How many policy settings the configuration holds.
 * @param timeOnly Whether seed time alone meets this tracker's obligations.
 * @param releaseRatio The ratio that frees a torrent on this tracker, when the server names one.
 * @returns The note.
 */
export function policyNote(catalogue: unknown, rows: number, timeOnly: boolean, releaseRatio: number | null = null): string {
  if (catalogue !== undefined) {
    if (rows === 0) return say("policyUnset");
    if (timeOnly) return say("timeOnlyGuidance");
    // THE FIGURE, NOT « A MARGIN »: the ratio the engine frees a torrent at is the floor plus its margin, and
    // the tracker says it (`releaseRatio`), as each obligation does (`requiredRatio`).
    return releaseRatio === null ? say("floorGuidance") : say("floorGuidanceFigure", { ratio: written(releaseRatio, 2) });
  }
  if (sharedQueryClient?.getQueryState(SETTINGS_KEY)?.status === "error") {
    return i18next.t("surfaces.error.lead", { subject: say("policyErrorSubject") });
  }
  watchCatalogue();
  return say("policyLoading");
}

/**
 * A sentence of the panel, in the interface's language.
 *
 * @param key The sentence's key under the Trackers page's words.
 * @param values What it names.
 * @returns The sentence.
 */
function say(key: string, values: Record<string, unknown> = {}): string {
  return i18next.t(`screens.trackers.${key}`, values);
}

/**
 * What the tracker's state says on its panel: on, off, or off and why.
 *
 * @param tracker The tracker, as its own answer carries it.
 * @returns The state in words.
 */
function stateOf(tracker: Tracker): string {
  if (tracker.disabled === null) return say("panel.active");
  const why = failureSentence(tracker) ?? noClientSentence(tracker);
  return why === null
    ? say("disabledByOperator")
    : say("panel.stateWithReason", { state: say("disabledByOperator"), reason: why });
}

/**
 * Whether seed time alone meets a tracker's obligations (its `economy.seed_time_only`).
 *
 * @param tracker The tracker's name.
 * @param settings The settings catalogue, flattened.
 * @returns True when the configuration says so; false when it does not, or holds no such setting.
 */
export function seedTimeOnly(tracker: string, settings: Setting[]): boolean {
  return settings.find((one) => one.key === `tracker.providers.${tracker}.economy.seed_time_only`)?.raw === true;
}

/**
 * How many rules of its policy a tracker states, for its note: none while no seed time is set.
 *
 * NO SEED TIME, NO RULE TO EXPLAIN: « un torrent est libéré dès que sa durée de partage minimale est atteinte »
 * stood over a duration nobody had set (LaCale, preprod reading, 2026-12-27).
 *
 * @param tracker The tracker's name.
 * @param settings The settings catalogue, flattened.
 * @param rows How many policy rows the panel draws.
 * @returns That count, or zero when the seed time is not set.
 */
export function statedRules(tracker: string, settings: Setting[], rows: number): number {
  const time = settings.find((one) => one.key === `tracker.providers.${tracker}.economy.min_seed_time`)?.raw;
  return time === undefined || time === null || time === "" ? 0 : rows;
}

/**
 * The tracker's policy, as actions raising each setting's own panel.
 *
 * ON A SEED-TIME-ONLY TRACKER THE RATIO FLOOR IS NOT A ROW (journeys 2026-12-25, draupnirr and v3x): the
 * server judges its obligations `time_only`, so « Ratio plancher : 1,0 » — the catalogue's default, nobody's
 * setting — and « the ratio from which a torrent can be removed without debt » said a rule that frees nothing.
 *
 * @param tracker The tracker's name.
 * @param settings The settings catalogue, flattened.
 * @returns One action per policy setting the configuration holds and the tracker's rule reads.
 */
export function policyActions(tracker: string, settings: Setting[]): Action[] {
  const timeOnly = seedTimeOnly(tracker, settings);
  return POLICY_FIELDS.flatMap(({ field, label }) => {
    if (timeOnly && field === "min_ratio") return [];
    const key = `tracker.providers.${tracker}.economy.${field}`;
    // BY ITS KEY, IN WHICHEVER FILE THE CATALOGUE SERVES IT: the local override holds it on some environments.
    const setting = settings.find((candidate) => candidate.key === key);
    const emptied = setting?.raw === null ? withoutValue(key) : undefined;
    return setting === undefined
      ? []
      : [{
          text: say("panel.policyRow", { label: i18next.t(label), value: emptied ?? settingInWords(setting.type, setting.raw, setting.precision) }),
          target: { setting: `${setting.file}:${key}` },
        }];
  });
}

/**
 * Whether a tracker answers, and since when it does not (maquette-blocked § 1.3): « Voir le tracker » on a
 * block waiting on it lands here, saying the cause.
 *
 * A TRACKER SWITCHED OFF IS NOT ASKED: « Joignable » beside « son compte n'est pas lu » said a reading
 * nobody makes. Off, the line is drawn only for an outage the server dates; on, as before.
 *
 * @param tracker The tracker, as its own answer carries it.
 * @returns The line, or none for a tracker that is off and has no dated outage.
 */
export function reachabilityLines(tracker: Tracker): FactLine[] {
  const down = !tracker.reachable && tracker.unreachableSince !== null;
  if (!isOn(tracker) && !down) return [];
  return [{
    c: say("panel.reachability"),
    v: down ? say("panel.unreachableSince", { time: momentOf(tracker.unreachableSince as number) }) : say("panel.reachable"),
  }];
}

/**
 * Builds a tracker's descriptor.
 *
 * @param name The tracker's configured name.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the roster has not landed or does not hold it.
 */
function trackerPanel(name: string, cache: PanelCache): PanelDescriptor | null {
  const tracker = cache.held<Tracker[]>(TRACKERS_KEY)?.find((one) => one.name === name);
  if (tracker === undefined) return null;
  const ratio = ratioOf(tracker);
  const reason = ratioReasonWords(tracker);
  const catalogue = cache.held<Schemas["SettingsTopic"][]>(SETTINGS_KEY);
  const settings = (catalogue ?? []).flatMap((topic) => topic.settings);
  // A SAVED ACTIVATION THE SERVER HAS NOT LOADED is said beside the state it runs in, as the row says it.
  const awaiting = awaitingRestartWords(savedAwaitingRestart(tracker, activationOf(tracker.name, settings)));
  const facts: FactLine[] = [
    {
      c: say("panel.state"),
      v: awaiting === null ? stateOf(tracker) : say("panel.stateWithReason", { state: stateOf(tracker), reason: awaiting }),
    },
    ...reachabilityLines(tracker),
    { c: say("panel.ratio"), v: ratio === null ? say("ratioUnknown") : written(ratio, 2) },
    // AN UNKNOWN ACCOUNT HAS NO TREND AND NO VOLUMES (K5-G6): the two lines are not drawn, never zeroed.
    ...(tracker.trend === null ? [] : [{ c: say("panel.trend"), v: say(`trends.${tracker.trend}`) }]),
    ...(tracker.figures === null ? [] : [{
      c: say("panel.volumes"),
      v: say("volumes", {
        downloaded: volumeOf(tracker.figures.downloadedBytes),
        uploaded: volumeOf(tracker.figures.uploadedBytes),
      }),
    },
    ...(tracker.figures.points === null ? [] : pointsFacts(tracker.figures.points)),
    // WHEN ALL OF THEM WERE READ: the account is asked once an hour, so a figure here may trail the site's.
    { c: readAtLabel(), v: momentOf(tracker.figures.observedAt) }]),
  ];
  const policy = policyActions(tracker.name, settings);
  const broken = tracker.brokenObligations;
  return {
    address: `tracker:${tracker.name}`,
    title: trackerName(tracker.name),
    meta: ratio === null ? say("ratioUnknown") : say("ratio", { ratio: written(ratio, 2) }),
    blocs: [
      { type: "faits", lignes: facts },
      // WHY THE RATIO IS UNKNOWN, said once, as a sentence under the facts: « Ratio inconnu » alone leaves the
      // operator nothing to do (DOIT-2). A sentence has no place as a fact's value, which the table keeps short
      // and flush right.
      reason === null ? null : { type: "note", text: reason },
      // THE ACCOUNT DAY BY DAY, only for one that was read: an unread account already says why above.
      tracker.figures === null ? null : { type: "trackerLedger", tracker: tracker.name },
      // WHAT THIS ENVIRONMENT TOOK FROM IT, beside the account's own volumes and never confused with them.
      { type: "countedDownloads", tracker: tracker.name },
      // ITS CROSS-SEED SWITCH, a row of its own beside the policy (S2) — never the activation's.
      { type: "crossSeedSwitch", tracker: tracker.name, summary: tracker.crossSeed, switched: switchedThisVisit.get(tracker.name) ?? null },
      { type: "note", text: policyNote(catalogue, statedRules(tracker.name, settings, policy.length), seedTimeOnly(tracker.name, settings), tracker.releaseRatio) },
      policy.length === 0 ? null : { type: "actions", actions: policy },
      broken.length === 0 ? null : { type: "note", text: say("panel.brokenLead") },
      broken.length === 0 ? null : {
        type: "faits",
        lignes: broken.map((row) => ({
          c: row.title,
          v: row.seen ? say("panel.brokenSeen") : say("panel.brokenUnseen", { date: dayOf(row.brokenAt) }),
        })),
      },
      // « VU » ON EACH ONE NOT SEEN: seen is not gone, the row stays, marked seen.
      // « VU » IS A WRITE (`trackers.control`), absent without it.
      broken.some((row) => !row.seen) && heldRights().holds("trackers.control") ? {
        type: "actions",
        secondary: true,
        actions: broken.filter((row) => !row.seen).map((row) => ({
          text: say("panel.seenAction", { title: row.title }),
          icone: icons.eye,
          target: { "obligation-seen": `${tracker.name}:${row.infoHash}` },
        })),
      } : null,
      {
        type: "actions",
        actions: [{ text: say("seeTorrents"), icone: icons.right, target: { "trackers-see": tracker.name } }],
      },
    ],
  };
}

registerProducer("tracker", {
  followsEvents: true,
  produce: trackerPanel,
  holds: (name, cache) => cache.held<Tracker[]>(TRACKERS_KEY)?.some((one) => one.name === name) ?? false,
  needs: () => [
    accountQuery,
    { queryKey: TRACKERS_KEY, queryFn: async () => read<Tracker[]>(TRACKERS_KEY[0]), right: "trackers.view" },
    { queryKey: SETTINGS_KEY, queryFn: async () => read<Schemas["SettingsTopic"][]>(SETTINGS_KEY[0]), right: "trackers.view" },
  ],
});
