// THE CROSS-SEED'S VERBS, declared to the tap registry: a tracker's switch, and
// what a torrent's panel does to one of its pairs.
//
// NOTHING IS DESTROYED WITHOUT CONSENT (NE-DOIT-PAS-6): a switch turned OFF, a
// pair cut, a title no longer shared each open a confirmation that NAMES what
// ends — the tracker, and every running obligation — and only the confirmation
// writes. Turning a switch back ON, and undoing an exclusion, destroy nothing
// and ask nothing.
//
// A TORRENT CREATED AND PUBLISHED AT A THIRD PARTY has its own verbs
// (`publication-verbs.ts`). A tracker's « accepte les uploads » switch writes at
// once, both ways: off, it cuts nothing published — and a cut says that a
// publication stays on the tracker (K7-G10).
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { dialog, toast } from "../../lib/shell-doors";
import { HELD, quietWhenCancelled, read, send, sharedQueryClient } from "../../lib/query-client";
import { pendingEdits } from "../../lib/pending-edits-door";
import { refusalWords } from "../../lib/refusal";
import type { DialogBlock } from "../../ui/dialog/contract";
import type { Schemas } from "../../lib/contract-schemas";
import { CATALOGUE_KEY, gesture, originOf, refresh, say } from "./cross-seed-gesture";
import { isPublished } from "./publication-verbs";
import { standsOpen, stateOf } from "./obligation-state";
import { downloadsKey, obligationsKey, trackersKey } from "./queries";
import { actIsTaken, whileTaken } from "../../lib/act-taken";

// The file the trackers' settings are kept in.
const TRACKER_FILE = "tracker";

/** What a switch's write did: turned on, off, or off with the running ones cut. */
export type SwitchWrite = "on" | "off" | "offStopped";

/** The trackers whose switch was changed in this visit, and how: « pris en compte à la prochaine passe ». */
export const switchedThisVisit = new Map<string, SwitchWrite>();

/** What a save of a tracker setting answers: whether the file had moved, and the cross-seeds it kept seeding. */
type SaveAnswer = { conflict: boolean; crossSeedsKeptSeeding: Schemas["CrossSeedsKeptSeeding"] };

// The status message each write earns, as the cut, the search and the exclusion each have one.
const SWITCH_DONE: Readonly<Record<SwitchWrite, string>> = {
  on: "switchOnDone",
  off: "switchOffDone",
  offStopped: "switchOffStoppedDone",
};

/**
 * The setting one tracker's cross-seed switch is kept under — the one Réglages draws.
 *
 * @param tracker The tracker's configured name.
 * @returns The setting's identity, `<file>:<key>`.
 */
export function crossSeedSetting(tracker: string): string {
  return `${TRACKER_FILE}:tracker.providers.${tracker}.cross_seed`;
}

/**
 * The setting one tracker's « accepte les uploads » switch is kept under — the one Réglages draws.
 *
 * @param tracker The tracker's configured name.
 * @returns The setting's identity, `<file>:<key>`.
 */
export function uploadsSetting(tracker: string): string {
  return `${TRACKER_FILE}:tracker.providers.${tracker}.accepts_uploads`;
}

/**
 * The client's entries and their obligations, as held — or asked for when not.
 *
 * A read the cache's reset cancels rejects: each caller lets it pass in silence.
 *
 * @returns Both reads' answers.
 */
async function held(): Promise<[Schemas["Downloads"], Schemas["Obligations"]]> {
  const client = sharedQueryClient;
  const ask = <Result>(key: string[]) =>
    client?.ensureQueryData({ queryKey: key, queryFn: async () => read<Result>(key[0]) }) as Promise<Result>;
  return Promise.all([ask<Schemas["Downloads"]>(downloadsKey), ask<Schemas["Obligations"]>(obligationsKey)]);
}

/**
 * The standing obligations a set of cross-seed entries owes — what a stop would end, their rules written or not.
 *
 * @param entries The cross-seeds' own entry hashes.
 * @param obligations Every obligation.
 * @returns Those neither met, broken nor released.
 */
export function runningOn(entries: readonly string[], obligations: Schemas["Obligation"][]): Schemas["Obligation"][] {
  return obligations.filter((obligation) => entries.includes(obligation.infoHash) && standsOpen(obligation));
}

/**
 * The paragraphs naming each running obligation a gesture would end « libérée » (M4).
 *
 * @param obligations The standing obligations.
 * @returns One paragraph each.
 */
export function obligationParagraphs(obligations: Schemas["Obligation"][]): DialogBlock[] {
  return obligations.map((obligation) => {
    // RULES NOT WRITTEN (row 1019): the same words the Trackers say, no « en cours ».
    const unwritten = stateOf(obligation) === "unknown";
    return {
      type: "paragraph",
      runs: [
        {
          text: say(unwritten ? "obligationUnwritten" : "obligation", {
            tracker: obligation.sourceTracker, title: obligation.title ?? "",
          }),
          strong: true,
        },
        { text: say(unwritten ? "obligationUnwrittenBody" : "obligationBody") },
      ],
    };
  });
}

/**
 * Writes one tracker setting over the version of its file the catalogue holds —
 * the SAME write Réglages makes — and says a conflict, a refusal or a write held
 * offline.
 *
 * THE CATALOGUE IS READ AGAIN ONLY WHEN IT WAS INVALIDATED, so a write offline
 * still leaves with the digest read and is held by the outbox.
 *
 * @param key The setting's key.
 * @param value What it takes.
 * @param query The write's query string.
 * @returns The write's answer once taken, null when it was not (held offline, conflicted, refused).
 */
async function writeTrackerSetting(key: string, value: boolean, query = ""): Promise<SaveAnswer | null> {
  try {
    const topics = await sharedQueryClient?.fetchQuery({
      queryKey: CATALOGUE_KEY,
      queryFn: async () => read<Schemas["SettingsTopic"][]>(CATALOGUE_KEY[0]),
      staleTime: Number.POSITIVE_INFINITY,
    });
    const digest = topics?.flatMap((topic) => topic.files).find((file) => file.name === TRACKER_FILE)?.digest ?? "";
    const answered = await send<SaveAnswer>(
      "PUT", `/api/v1/config/files/${TRACKER_FILE}${query}`, { edits: { [key]: value }, digest });
    if (answered === HELD) {
      toast?.show({ message: say("held") });
      return null;
    }
    if (answered && !answered.conflict) {
      // An edit of this file waiting over the same version is not conflicted by this write.
      await pendingEdits()?.written(TRACKER_FILE, digest);
      return answered;
    }
    toast?.show({ message: say("conflict") });
  } catch (failure) {
    toast?.show({ message: refusalWords(failure, "refusals.internal") });
  }
  await refresh();
  return null;
}

/**
 * What a switch turned off with its running pairs says once written: every one
 * cut, or how many are kept seeding and why — one that still owes its seeding, or
 * of which nothing says it does not, is never cut (unknown is never free).
 *
 * @param tracker The tracker's configured name.
 * @param kept The running cross-seeds the write kept seeding, by why.
 * @returns The status message.
 */
export function switchStoppedWords(tracker: string, kept: Schemas["CrossSeedsKeptSeeding"]): string {
  if (kept.owed + kept.unknown === 0) return say(SWITCH_DONE.offStopped, { tracker });
  return [
    say("switchOffKeptDone", { tracker }),
    ...(kept.owed > 0 ? [i18next.t("verbs.crossSeed.switchOffKeptOwed", { count: kept.owed })] : []),
    ...(kept.unknown > 0 ? [i18next.t("verbs.crossSeed.switchOffKeptUnknown", { count: kept.unknown })] : []),
  ].join(" ");
}

/**
 * Writes one tracker's cross-seed switch — the SAME write Réglages makes — and,
 * when asked, stops the pairs running there in that SAME call.
 *
 * @param tracker The tracker's configured name.
 * @param on Whether the switch is turned on.
 * @param stopRunning Whether the running pairs stop too.
 * @param control The switch tapped, when the write leaves at the tap.
 */
async function writeSwitch(tracker: string, on: boolean, stopRunning: boolean, control?: Element | null): Promise<void> {
  // TAKEN AT THE TAP: the switch is busy and the change said in progress until the file is written.
  await whileTaken(`cross-seed-switch:${tracker}`, say("switchGoing", { tracker }), control,
    () => writeSwitchTaken(tracker, on, stopRunning));
}

/**
 * Writes a cross-seed switch already taken, and says what the write did.
 *
 * @param tracker The tracker's configured name.
 * @param on Whether the switch is turned on.
 * @param stopRunning Whether the running pairs stop too.
 */
async function writeSwitchTaken(tracker: string, on: boolean, stopRunning: boolean): Promise<void> {
  const query = stopRunning ? "?stopRunningCrossSeeds=true" : "";
  const answered = await writeTrackerSetting(`tracker.providers.${tracker}.cross_seed`, on, query);
  if (!answered) return;
  const kept = answered.crossSeedsKeptSeeding;
  // SOME KEPT SEEDING: the tracker's row says « ceux en cours continuent », which is true of those.
  const allStopped = stopRunning && kept.owed + kept.unknown === 0;
  const write: SwitchWrite = on ? "on" : allStopped ? "offStopped" : "off";
  switchedThisVisit.set(tracker, write);
  await refresh();
  toast?.show({
    message: !on && stopRunning ? switchStoppedWords(tracker, kept) : say(SWITCH_DONE[write], { tracker }),
  });
}

/**
 * Whether cutting one origin's pair leaves its entry in the client: the operator's
 * own torrent, or one another running pair holds.
 *
 * @param pair A running pair.
 * @returns True when the torrent stays, with its obligation.
 */
function staysWhenCut(pair: Schemas["CrossSeedPair"]): boolean {
  return pair.adopted || pair.entryShared;
}

/**
 * Opens the confirmation for turning one tracker's cross-seed off.
 *
 * @param tracker The tracker's configured name.
 */
export function openSwitchConfirm(tracker: string): void {
  void held().then(([downloads, obligations]) => {
    const running = downloads.downloads.flatMap((entry) => entry.crossSeed?.pairs ?? [])
      .filter((pair) => pair.tracker === tracker && pair.state === "active");
    const ending = runningOn(
      running.flatMap((pair) => pair.adopted || pair.entryHash === null ? [] : [pair.entryHash]), obligations.items);
    // UNCHECKED BY DEFAULT (round 9 Q5): the switch cuts NEW cross-seeds only.
    let stopRunning = false;
    const body: DialogBlock[] = [
      { type: "paragraph", runs: [{ text: say("switchBody", { tracker }) }] },
      {
        type: "paragraph",
        runs: [{
          text: running.length === 0
            ? say("switchNoneRunning", { tracker })
            : i18next.t("verbs.crossSeed.switchRunning", { count: running.length, tracker }),
        }],
      },
      {
        type: "check",
        label: say("stopRunning", { tracker }),
        checked: stopRunning,
        toggle: (checked) => {
          stopRunning = checked;
        },
      },
      ...(running.some(isPublished)
        ? [{ type: "paragraph" as const, runs: [{ text: say("switchPublished", { tracker }) }] }] : []),
      ...(ending.length === 0 ? [] : [{ type: "paragraph" as const, runs: [{ text: say("switchEnding") }] }]),
      ...obligationParagraphs(ending),
    ];
    dialog?.open({
      heading: say("switchHeading", { tracker }),
      body,
      actions: [
        { text: say("switchConfirm"), tone: "danger", run: () => void writeSwitch(tracker, false, stopRunning) },
        { text: say("cancel"), tone: "ghost", dismiss: true },
      ],
    });
  }, quietWhenCancelled);
}

/* THE SWITCH ON A TRACKER'S PANEL: off asks first, on writes at once. */
registerVerb("cross-seed-switch", (tracker, element) => {
  const summary = sharedQueryClient?.getQueryData<Schemas["Tracker"][]>(trackersKey)?.find((one) => one.name === tracker);
  if (summary === undefined) return;
  // A WRITE OF THIS SWITCH IN PROGRESS: the read still says the value before it, and a tap now would ask the reverse.
  if (actIsTaken(`cross-seed-switch:${tracker}`)) return;
  if (summary.crossSeed.enabled) openSwitchConfirm(tracker);
  else void writeSwitch(tracker, true, false, element);
});

/**
 * Opens the confirmation for cutting one pair: its entry leaves the client
 * WITHOUT its files, its obligation closes « libérée », and the pair is
 * excluded from the engine's next passes — all in one call (round 9 Q5, Q8, Q11).
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker.
 */
export function openCutConfirm(infoHash: string, tracker: string): void {
  void held().then(([downloads, obligations]) => {
    const origin = originOf(downloads, infoHash);
    const pair = origin?.crossSeed?.pairs.find((one) => one.tracker === tracker);
    if (origin === undefined || pair === undefined) return;
    const kept = staysWhenCut(pair);
    const ending = runningOn(kept || pair.entryHash === null ? [] : [pair.entryHash], obligations.items);
    dialog?.open({
      heading: say("cutHeading", { tracker }),
      body: [
        {
          type: "paragraph",
          runs: [{
            text: origin.tracker === null
              ? say(kept ? "cutBodyKeptAlone" : "cutBodyAlone", { title: origin.title, tracker })
              : say(kept ? "cutBodyKept" : "cutBody", { title: origin.title, tracker, origin: origin.tracker }),
          }],
        },
        { type: "paragraph", runs: [{ text: say("cutMemory", { tracker }) }] },
        ...(isPublished(pair) ? [{ type: "paragraph" as const, runs: [{ text: say("cutPublished", { tracker }) }] }] : []),
        ...obligationParagraphs(ending),
      ],
      actions: [
        {
          text: say("cutConfirm"),
          tone: "danger",
          run: () => void gesture(
            "POST", `/api/v1/torrents/${encodeURIComponent(infoHash)}/cross-seed/${encodeURIComponent(tracker)}/cut`,
            undefined, () => say("cutDone", { tracker }),
          ),
        },
        { text: say("cancel"), tone: "ghost", dismiss: true },
      ],
    });
  }, quietWhenCancelled);
}

/**
 * Opens the confirmation for « Ne plus partager ce titre »: every running pair
 * cut the way one is, the whole title excluded on every tracker, the origin
 * untouched (round 9 Q11, M4).
 *
 * @param infoHash The origin's hash.
 */
export function openTitleConfirm(infoHash: string): void {
  void held().then(([downloads, obligations]) => {
    const origin = originOf(downloads, infoHash);
    if (origin === undefined) return;
    const running = (origin.crossSeed?.pairs ?? []).filter((pair) => pair.state === "active");
    const leaving = running.filter((pair) => !staysWhenCut(pair));
    const kept = running.filter(staysWhenCut);
    const ending = runningOn(leaving.flatMap((pair) => pair.entryHash === null ? [] : [pair.entryHash]), obligations.items);
    const named = (key: string, pairs: typeof running) => pairs.length === 0 ? [] : [{
      type: "paragraph" as const,
      runs: [{ text: say(key, { trackers: pairs.map((pair) => pair.tracker).join(", ") }) }],
    }];
    dialog?.open({
      heading: say("titleHeading", { title: origin.title }),
      body: [
        { type: "paragraph", runs: [{ text: say("titleBody") }] },
        ...named("titleRunning", leaving),
        ...named("titleKept", kept),
        ...running.filter(isPublished).map((published) => ({
          type: "paragraph" as const, runs: [{ text: say("cutPublished", { tracker: published.tracker }) }],
        })),
        ...obligationParagraphs(ending),
        {
          type: "paragraph",
          runs: [{
            text: origin.tracker === null ? say("titleOriginAlone") : say("titleOrigin", { origin: origin.tracker }),
          }],
        },
      ],
      actions: [
        {
          text: say("titleConfirm"),
          tone: "danger",
          run: () => void gesture(
            "PUT", `/api/v1/torrents/${encodeURIComponent(infoHash)}/cross-seed/exclusions`, { tracker: null },
            () => say("titleDone", { title: origin.title }),
          ),
        },
        { text: say("cancel"), tone: "ghost", dismiss: true },
      ],
    });
  }, quietWhenCancelled);
}

/**
 * Lifts an exclusion — undoing is never destructive, so nothing is asked first.
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker, or null for the whole title.
 * @param message What is said once it is lifted.
 */
function include(infoHash: string, tracker: string | null, message: string): void {
  void gesture("DELETE", `/api/v1/torrents/${encodeURIComponent(infoHash)}/cross-seed/exclusions`, { tracker }, () => message);
}

/* A PAIR'S CUT, from the torrent's panel: `<origin hash>:<tracker>`. */
registerVerb("cross-seed-cut", (value) => {
  const [infoHash, tracker] = value.split(":");
  if (infoHash && tracker) openCutConfirm(infoHash, tracker);
});

/* THE TITLE, as a whole, from the origin's panel. */
registerVerb("cross-seed-exclude-title", (infoHash) => openTitleConfirm(infoHash));

/* THE UNDOS, at once. */
registerVerb("cross-seed-include", (value) => {
  const [infoHash, tracker] = value.split(":");
  if (infoHash && tracker) include(infoHash, tracker, say("includeDone", { tracker }));
});
registerVerb("cross-seed-include-title", (infoHash) => {
  const title = sharedQueryClient?.getQueryData<Schemas["Downloads"]>(downloadsKey)?.downloads
    .find((entry) => entry.infoHash === infoHash)?.title ?? "";
  include(infoHash, null, say("includeTitleDone", { title }));
});

/** The searches asked and not yet answered: a second tap asks nothing (DOIT-4). */
const asking = new Set<string>();

/**
 * Asks ONE search — a pair, or every pair of an origin the engine would act on
 * — and says it is queued, never « occupé ». The pair reads « en file » until
 * the search's outcome arrives on the stream (F59).
 *
 * @param infoHash The origin's hash.
 * @param tracker The pair's tracker, or null for every pair.
 */
function search(infoHash: string, tracker: string | null): void {
  const subject = `${infoHash}:${tracker ?? ""}`;
  if (asking.has(subject)) return;
  asking.add(subject);
  void gesture<{ queued: boolean; trackers: string[]; startsAt: number | null }>(
    "POST", `/api/v1/torrents/${encodeURIComponent(infoHash)}/cross-seed/search`, { tracker },
    (answer) => say(answer !== undefined && answer.startsAt !== null ? "searchWaiting" : "searchQueued"),
  ).finally(() => asking.delete(subject));
}

/* « CHERCHER UN CROSS-SEED » on a pair, from the torrent's panel: `<origin hash>:<tracker>`. */
registerVerb("cross-seed-search", (value) => {
  const [infoHash, tracker] = value.split(":");
  if (infoHash && tracker) search(infoHash, tracker);
});

/* THE CARD'S LEFT DRAWER: every pair of the origin the engine would act on, in its one search. */
registerVerb("cross-seed-search-all", (infoHash) => search(infoHash, null));

/**
 * Writes one tracker's « accepte les uploads » switch — the SAME write Réglages
 * makes (round 11 OPEN 2 = B). Nothing published is withdrawn, so nothing is asked.
 *
 * @param tracker The tracker's configured name.
 * @param on Whether the tracker accepts uploads.
 * @param control The switch tapped.
 */
async function writeUploads(tracker: string, on: boolean, control?: Element | null): Promise<void> {
  // TAKEN AT THE TAP: a second tap while the write is out would write the same value again.
  // The switch says it by itself: flipped back at the read, held busy meanwhile; no standing words.
  await whileTaken(`uploads-switch:${tracker}`, null, control, async () => {
    if (!await writeTrackerSetting(`tracker.providers.${tracker}.accepts_uploads`, on)) return;
    await refresh();
    toast?.show({ message: say(on ? "uploadsOnDone" : "uploadsOffDone", { tracker }) });
  });
}

/* « ACCEPTE LES UPLOADS » ON A TRACKER'S PANEL: written at once, both ways. */
registerVerb("uploads-switch", (tracker, element) => {
  const summary = sharedQueryClient?.getQueryData<Schemas["Tracker"][]>(trackersKey)?.find((one) => one.name === tracker);
  if (summary !== undefined) void writeUploads(tracker, !summary.crossSeed.acceptsUploads, element);
});
