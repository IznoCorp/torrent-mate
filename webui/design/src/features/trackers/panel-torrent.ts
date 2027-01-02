// A torrent's panel — what a tap on a torrent card's body raises.
//
// THE PANEL'S GENERIC BLOCKS ONLY: the entry's facts, then its actions. Every
// fact is said, and said « inconnu » when the client does not give it — a blank
// would read as nothing to say. Its subject is the entry: its hash and the
// tracker it runs on, `<hash>:<tracker>`.
//
// ADDRESSED, `torrent:<hash>:<tracker>` — the push of an obligation met or
// released lands here (the operator, 2026-10-03). The address names the PAIR,
// never a position in the client's list, so it stays true as torrents come and
// go; and a torrent that has LEFT the client is still a subject while the engine
// holds its obligation: its panel then says it is gone and why, from the
// obligation alone — the message on the torrent, never a second « released » list.
import { accountQuery, heldRights } from "../../lib/account";
import i18next from "i18next";
import { icons } from "../../lib/shell-doors";
import type { Schemas } from "../../lib/contract-schemas";
import { registerProducer, type Action, type FactLine, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { identityTarget, providerAddress } from "../../lib/held-identity";
import { read } from "../../lib/query-client";
import { sizeOf, written } from "../../lib/byte-size";
import { dayOf } from "./format";
import { entryKey, type Download, type Obligation } from "./queries";
import { ORIGIN_MARK, deadlineOf, episodeCode, errorOf, owedBy, notAskedOf, sourcesOf, transferOf } from "./torrent-card";
import { isSeeding } from "./cross-seed-state";
import { withheldSentences } from "../../lib/replacement-withheld";
import { stateOf } from "./obligation-state";
import { isRatioUnfinished, isUnfinished } from "./ratio-unfinished";
import { messageOf } from "./obligation-outcome";
import { ruleShownInWords } from "./rule-words";
import { costInWords } from "../../lib/ratio-cost";
// What the torrent gave back, a block that reads it itself.
import "./panel-ratio-measures";
// The cross-seed block an origin's panel draws, declared to the panel as it evaluates.
import "./panel-cross-seed";
// The obligation's outcome, the message that leads the panel.
import "./panel-obligation-outcome";
import { lostSeedCards } from "../../lib/arrival-slots";
import { lostSeedSaid } from "../../lib/lost-seed";
import { listedEntries } from "../../lib/client-answer";
import { currentQueueQuery, type AcquisitionQueue } from "../../lib/queue";
import { trackerName } from "../../lib/tracker-name";
import { DOWNLOADS_KEY, OBLIGATIONS_KEY } from "../../lib/query-keys";

/**
 * A sentence of the panel, in the interface's language.
 *
 * @param key The sentence's key under the panel's words.
 * @param values What it names.
 * @returns The sentence.
 */
function say(key: string, values: Record<string, string> = {}): string {
  return i18next.t(`screens.torrents.panel.${key}`, values);
}

// Seconds in an hour: the seed time is served in seconds and said in hours.
const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_MINUTE = 60;

// With no obligation row bound, what the « Obligation » line says from the served deadline state, word for
// word with the card (row 913): never « aucune » beside a deadline saying seeding is owed (row 880), nor
// where nothing tells that nothing is owed (rows 833, 836 L7); a closed one without the date no row gives.
const UNBOUND_OBLIGATION: Record<Download["deadlineState"], string> = {
  dated: "obligationRunning",
  seedTimeUnknown: "obligationRunning",
  owedUndated: "obligationUnrecorded",
  rulesUnwritten: "obligationRulesUnwritten",
  rulesUnknown: "obligationUnknown",
  met: "obligationMetUndated",
  breached: "obligationBrokenUndated",
  released: "obligationReleasedUndated",
  nothingOwed: "obligationNothingOwed",
};

/**
 * What an obligation says on the panel: nothing owed, running, met (and by which arm), broken, released, or — with no
 * row bound — what the served deadline state says of it.
 *
 * @param obligation The obligation the entry owes, when it owes one.
 * @param state The entry's served deadline state, read when no obligation is bound.
 * @returns The obligation in words.
 */
function obligationOf(obligation: Obligation | undefined, state?: Download["deadlineState"]): string {
  if (obligation === undefined) return say((state && UNBOUND_OBLIGATION[state]) ?? "obligationUnknown");
  switch (stateOf(obligation)) {
    case "nothingOwed":
      return say("obligationNothingOwed");
    case "released":
      return say("obligationReleased", { date: dayOf(obligation.releasedAt ?? obligation.addedAt) });
    case "broken":
      return say("obligationBroken", { date: dayOf(obligation.breachedAt ?? obligation.addedAt) });
    case "unknown":
      // THE RULES ARE NOT WRITTEN: the Trackers' own words, never « en cours ».
      return say("obligationRulesUnwritten");
    case "met":
      // DATED while the sweep's stamp holds; else MET SINCE A STRICTER RULE BOUND IT: by the arm that
      // holds today, never the old stamp's date.
      if (obligation.satisfiedAt === null) return say(`obligationMetNowBy.${obligation.satisfiedBy}`);
      return obligation.satisfiedBy === null
        ? say("obligationMet", { date: dayOf(obligation.satisfiedAt) })
        : say(`obligationMetBy.${obligation.satisfiedBy}`, { date: dayOf(obligation.satisfiedAt) });
    default:
      // STAMPED UNDER A LOOSER RULE THAN TODAY'S (row 960): owed again, and the panel says why.
      return obligation.metEarlierAt === null
        ? say("obligationRunning")
        : say("obligationMetEarlier", { date: dayOf(obligation.metEarlierAt) });
  }
}

/**
 * Hours, as the panel writes them.
 *
 * @param seconds A duration, in seconds.
 * @returns The hours, rounded.
 */
function hoursOf(seconds: number): string {
  return say("hours", { hours: written(seconds / SECONDS_PER_HOUR, 0) });
}

/**
 * The hours a torrent has shared, FLOORED: 71.68 h are « 71 h », never « 72 h » beside a « Partage dû » of 72 h,
 * which would read the due as reached while the obligation still runs (row 1005, finding B). Only the hours
 * really completed are said.
 *
 * @param seconds The seed time the torrent has accumulated, in seconds.
 * @returns The whole hours completed, written.
 */
export function hoursSharedOf(seconds: number): string {
  return written(Math.floor(seconds / SECONDS_PER_HOUR), 0);
}

/**
 * The time a torrent has shared, as the « Relevé » says it: whole hours completed, and under an hour its whole
 * minutes — « 0 h partagées » read as a torrent that never shared, of one that has for forty minutes. A torrent
 * that has not shared at all says so: « under a minute » would read as one that has.
 *
 * @param seconds The seed time the torrent has accumulated, in seconds.
 * @returns The sentence.
 */
export function sharedTimeOf(seconds: number): string {
  if (seconds <= 0) return say("observedSeedNone");
  if (seconds >= SECONDS_PER_HOUR) return say("observedSeedTime", { hours: hoursSharedOf(seconds) });
  const minutes = Math.floor(seconds / SECONDS_PER_MINUTE);
  return minutes > 0 ? say("observedSeedMinutes", { minutes: written(minutes, 0) }) : say("observedSeedUnderMinute");
}

/**
 * A ratio floor or margin in as few decimals as it holds, one at least: 1,0, 0,1, 0,75.
 *
 * @param value The figure.
 * @returns The figure in words.
 */
function floorWritten(value: number): string {
  return written(value, Number.isInteger(Math.round(value * 100) / 10) ? 1 : 2);
}

/**
 * The ratio that frees an obligation, with what makes it: the minimum of the rule applied (the binding
 * floor, which is the written rule's where that binds) plus the margin, from the served figures
 * (« 1,10 = minimum de la règle appliquée 1,0 + marge 0,1 »).
 *
 * @param obligation The obligation.
 * @param required The ratio that frees it, served.
 * @returns The line's value.
 */
function ratioFrees(obligation: Obligation, required: number): string {
  // Rounded so that 1.1 - 1.0 reads 0.1, not a float's 0.10000000000000009.
  const margin = Math.round((required - obligation.minimumRatio) * 1e9) / 1e9;
  return say("ratioFreesValue", {
    ratio: written(required, 2), floor: floorWritten(obligation.minimumRatio), margin: floorWritten(margin),
  });
}

/**
 * What an obligation OWES and what the torrent has done towards it (row 836, L7): which rule binds it when the
 * written one and today's differ (row 960), the seed time owed, the ratio that frees it, and the torrent's own
 * ratio and seed time as the sweep last read them.
 *
 * THE RATIO LINE IS DRAWN ONLY WHERE A RATIO FREES IT (row 907): a time-only or unknown rule is served no
 * `requiredRatio`, and a figure that frees nothing is never said. Where drawn, it says its margin.
 *
 * AN UNKNOWN RULE OWES NO DURATION (row 1019): « Partage dû » says the rules are not written, never « 0 h »,
 * and no ratio line is drawn.
 *
 * @param obligation The obligation the entry owes.
 * @param ratioSaid The torrent's ratio as the panel's own line writes it.
 * @returns The lines: the seed time owed, the ratio that frees it where one does, what the torrent has done.
 */
function owedLines(obligation: Obligation, ratioSaid: string): FactLine[] {
  const unknown = stateOf(obligation) === "unknown";
  const read = obligation.observedRatio === null ? null : written(obligation.observedRatio, 2);
  const observed = [
    // ONE FIGURE, SAID ONCE: the sweep's ratio is drawn only where it differs from the one the line above says.
    read === null || read === ratioSaid ? null : say("observedRatio", { ratio: read }),
    obligation.accumulatedSeedTimeSeconds === null ? null
      : sharedTimeOf(obligation.accumulatedSeedTimeSeconds),
  ].filter((part): part is string => part !== null);
  const done = { c: say("observed"), v: observed.length === 0 ? say("notObserved") : observed.join(" · ") };
  // A CROSS-SEED OWES NOTHING: no seed time, no ratio that frees — only what it has shared.
  if (stateOf(obligation) === "nothingOwed") return [done];
  // WHICH RULE THE FLOORS ARE (row 960), said only where the written rule and today's differ.
  const shown = ruleShownInWords(obligation);
  return [
    ...(shown === null ? [] : [{ c: say("ruleShown"), v: shown }]),
    { c: say("seedOwed"), v: unknown ? say("obligationRulesUnwritten") : hoursOf(obligation.minimumSeedTimeSeconds) },
    ...(unknown || obligation.requiredRatio === null ? [] : [{ c: say("ratioFrees"), v: ratioFrees(obligation, obligation.requiredRatio) }]),
    done,
  ];
}

/**
 * The entry's facts, in the order the card reads them.
 *
 * @param entry The download client's entry.
 * @param obligation The obligation it owes, when it owes one.
 * @returns The facts, every absence said.
 */
export function factsOf(entry: Download, obligation: Obligation | undefined): FactLine[] {
  const code = episodeCode(entry);
  // NOTHING IS OWED YET on a ratio torrent still arriving: the line says it, and no floor nor date follows.
  const notYet = isRatioUnfinished(entry);
  const deadline = notYet ? null : deadlineOf(entry);
  const medium = entry.ids === null ? say("unknown") : code === "" ? entry.title : `${entry.title} · ${code}`;
  const lines: FactLine[] = [
    { c: say("name"), v: entry.name, dotted: true },
    { c: say("medium"), v: medium },
    ...(entry.tracker === null ? [] : [{ c: say("tracker"), v: trackerName(entry.tracker) }]),
    { c: say("origin"), v: i18next.t(`screens.torrents.${ORIGIN_MARK[entry.provenance].line ?? ORIGIN_MARK[entry.provenance].word}`) },
    {
      c: say("state"),
      v: [i18next.t(`screens.torrents.states.${entry.state}`), errorOf(entry)].filter(Boolean).join(" — "),
    },
    { c: say("size"), v: sizeOf(entry.sizeBytes) },
    // WHAT THE TRACKER STATED WHEN THE RELEASE WAS TAKEN, and no line where it said nothing.
    ...(entry.freeleech === true || entry.freeleech === false
      ? [{ c: say("freeleech"), v: say(entry.freeleech ? "freeleechYes" : "freeleechNo") }]
      : []),
    // FIXED AT THE TAKE, and no line for an entry no grab of the application took: it cost it nothing to say.
    ...(entry.ratioCost ? [{ c: i18next.t("ratioCost.title"), v: costInWords(entry.ratioCost) }] : []),
  ];
  if (isUnfinished(entry)) {
    lines.push({ c: say("progress"), v: i18next.t("screens.torrents.progress", { percent: written(entry.progress * 100, 0) }) });
  }
  lines.push(
    { c: say("transfer"), v: transferOf(entry).text },
    { c: say("sources"), v: sourcesOf(entry) },
    // THE LABEL SAYS « AJOUTÉ LE », so the value is the day alone (B-614) — the card's sentence is the card's.
    { c: say("added"), v: entry.addedAt === null ? say("unknown") : dayOf(entry.addedAt) },
    // THE TORRENT'S OWN RATIO, named so: « sur ce tracker » read as the account's (preprod reading, 2026-12-26).
    { c: say("ratio"), v: written(entry.ratio, 2) },
    { c: say("obligation"), v: notYet ? say("obligationNotYet") : obligationOf(obligation, entry.deadlineState) },
    ...(obligation === undefined || notYet ? [] : owedLines(obligation, written(entry.ratio, 2))),
    ...(obligation?.crossSeedOf ? [{ c: say("crossSeedOf"), v: obligation.crossSeedOf.title }] : []),
    // A CLOSED OBLIGATION HAS NO DEADLINE LINE: the « Obligation » line above says it, with its date.
    ...(deadline === null ? [] : [{ c: say("deadline"), v: deadline.words }]),
  );
  return lines;
}

/**
 * The panel of a torrent whose client does not answer: it may well still hold it, so nothing says that it left.
 *
 * @param off Whether the client is switched off rather than silent.
 * @param obligation The obligation the pair owes, when one is known.
 * @param subject The pair, `<hash>:<tracker>`.
 * @returns The descriptor: the client's silence, and what the obligation says alone.
 */
function silentPanel(off: boolean, obligation: Obligation | undefined, subject: string): PanelDescriptor {
  const title = i18next.t(`screens.torrents.${off ? "clientOff" : "clientUnavailable"}`);
  const body = i18next.t(`screens.torrents.${off ? "clientOffBody" : "clientUnavailableBody"}`);
  if (obligation === undefined) return { address: `torrent:${subject}`, title, blocs: [{ type: "note", text: body }] };
  return gonePanel(obligation, subject, `${title} ${body}`);
}

/**
 * The panel of a torrent that has left the client: its obligation alone says it.
 *
 * @param obligation The obligation the pair owed.
 * @param subject The pair, `<hash>:<tracker>`.
 * @param silence What is said in place of « gone » while the client does not answer.
 * @returns The descriptor: the outcome, the fact that it is gone, the obligation's own facts.
 */
function gonePanel(obligation: Obligation, subject: string, silence?: string): PanelDescriptor {
  const message = messageOf(obligation);
  return {
    address: `torrent:${subject}`,
    title: obligation.title ?? obligation.infoHash,
    meta: obligation.sourceTracker,
    blocs: [
      message === null ? null : { type: "obligationOutcome", message },
      { type: "note", text: silence ?? say("gone") },
      {
        type: "faits",
        lignes: [
          { c: say("tracker"), v: trackerName(obligation.sourceTracker) },
          { c: say("added"), v: dayOf(obligation.addedAt) },
          { c: say("obligation"), v: obligationOf(obligation) },
        ],
      },
      // WHAT IT GAVE BACK while it was held, kept after it left.
      silence === undefined
        ? { type: "torrentYield", infoHash: obligation.infoHash, shared: obligation.crossSeedOf != null, left: true } : null,
    ],
  };
}

/**
 * The client's entry and the obligation of one pair, as the cache holds them.
 *
 * @param subject The pair, `<hash>:<tracker>`.
 * @param cache What the query cache holds.
 * @returns The entry when the client still holds it, and the obligation the pair owes.
 */
function pairOf(subject: string, cache: PanelCache): { entry: Download | undefined; owed: Obligation | undefined } {
  const [infoHash, tracker] = subject.split(":");
  const entry = listedEntries(cache.held<Schemas["Downloads"]>(DOWNLOADS_KEY))
    ?.find((one) => entryKey(one) === `${infoHash}:${tracker}`);
  const obligations = cache.held<Schemas["Obligations"]>(OBLIGATIONS_KEY)?.items ?? [];
  const owed = entry !== undefined
    ? owedBy(entry, obligations)
    : obligations.find((one) => one.infoHash === infoHash && one.sourceTracker === tracker);
  return { entry, owed };
}

/**
 * Builds a torrent's descriptor.
 *
 * @param subject The entry, `<hash>:<tracker>`.
 * @param cache What the query cache holds.
 * @returns The descriptor — the gone torrent's when the client no longer holds
 *     it but its obligation is known — or null while neither has landed.
 */
function torrentPanel(subject: string, cache: PanelCache): PanelDescriptor | null {
  const { entry, owed } = pairOf(subject, cache);
  const answer = cache.held<Schemas["Downloads"]>(DOWNLOADS_KEY);
  if (answer !== undefined && listedEntries(answer) === undefined) {
    // ITS OBLIGATION STILL ON ITS WAY, the panel waits for it: it carries the title.
    return cache.held(OBLIGATIONS_KEY) === undefined ? null : silentPanel(answer.clientOff, owed, subject);
  }
  if (entry === undefined) return owed === undefined ? null : gonePanel(owed, subject);
  // A LINKED ENTRY LEADS TO ITS MEDIUM'S SHEET; an unlinked one to its folder's
  // resolution, when the engine holds a folder for it — and says so when not.
  const path: Action | null = providerAddress(entry.ids, entry.kind) !== null
    ? { text: say("seeSheet"), icone: icons.eye, target: { mediasheet: entry.title, ...identityTarget(entry.ids, entry.kind) } }
    : entry.folder !== null
      ? { text: say("identify"), icone: icons.play, ton: "primary", target: { resolution: entry.folder } }
      : null;
  // A CROSS-SEED'S OBLIGATION SAYS WHOSE COPY IT IS, and leads to the original's sheet (S4).
  const origin = owed?.crossSeedOf ?? null;
  const toOrigin: Action | null = origin === null || providerAddress(origin.media, entry.kind) === null
    ? null
    : { text: say("seeOrigin"), icone: icons.eye, target: { mediasheet: origin.title, ...identityTarget(origin.media, entry.kind) } };
  const message = messageOf(owed);
  const notAsked = notAskedOf(entry);
  const queue = cache.held<AcquisitionQueue>(currentQueueQuery().queryKey);
  const lost = queue === undefined ? undefined
    : lostSeedCards(queue).find((one) => `${one.infoHash}:${one.tracker}` === subject);
  return {
    address: `torrent:${subject}`,
    title: entry.title,
    meta: entry.tracker === null ? undefined : trackerName(entry.tracker),
    blocs: [
      // THE OUTCOME LEADS: it is what the push sent the reader here to read.
      message === null ? null : { type: "obligationOutcome", message },
      // ITS FILES LEFT THE DISK: its card of « À traiter » opens here, and holds two lines of this alone.
      lost === undefined ? null : { type: "note", text: lostSeedSaid(lost) },
      // ANOTHER FILM THAN THE ONE ASKED FOR, said as the request's own panel says it.
      notAsked === null ? null : { type: "note", text: notAsked },
      // A DEAD DOWNLOAD WHOSE REPLACEMENT IS HELD BACK says since when and why — the cause last read, with its date (row 954).
      ...(entry.replacementWithheld
        ? withheldSentences(entry.replacementWithheld, dayOf).map((text) => ({ type: "note" as const, text }))
        : []),
      { type: "faits", lignes: factsOf(entry, owed) },
      // WHAT IT GAVE BACK for the room it takes: a complete torrent's alone.
      entry.progress < 1 ? null : { type: "torrentYield", infoHash: entry.infoHash, shared: entry.provenance === "crossSeed", left: false },
      path === null ? { type: "note", text: say("noFolder") } : null,
      // AN ORIGIN'S CROSS-SEED, tracker by tracker — never repeated on a cross-seed's own entry.
      // AN ORIGIN FROM NONE OF THE CONFIGURED TRACKERS has its block too: it may be offered on one.
      entry.crossSeed === null ? null : {
        type: "crossSeed",
        origin: {
          infoHash: entry.infoHash, name: entry.name, tracker: entry.tracker, progress: entry.progress,
          seeding: isSeeding(entry),
        },
        pairs: entry.crossSeed.pairs,
        titleExcluded: entry.crossSeed.titleExcluded,
      },
      {
        type: "actions",
        actions: [
          path,
          toOrigin,
          // REMOVING IS A WRITE (`trackers.control`), absent without it.
          !heldRights().holds("trackers.control") ? null : {
            text: i18next.t("screens.torrents.remove"),
            icone: icons.trash,
            ton: "danger",
            target: { "torrent-remove": entryKey(entry) },
          },
        ],
      },
    ],
  };
}

registerProducer("torrent", {
  followsEvents: true,
  produce: torrentPanel,
  // A FUNCTION, NOT A LIST: resolved when a panel is asked for, never prefilled at
  // boot.
  needs: () => [
    accountQuery,
    { queryKey: DOWNLOADS_KEY, queryFn: async () => read<Schemas["Downloads"]>(DOWNLOADS_KEY[0]), right: "trackers.view" },
    { queryKey: OBLIGATIONS_KEY, queryFn: async () => read<Schemas["Obligations"]>(OBLIGATIONS_KEY[0]), right: "trackers.view" },
  ],
  // HELD while the client holds the entry OR the engine holds the pair's obligation.
  holds: (subject, cache) => {
    const { entry, owed } = pairOf(subject, cache);
    return entry !== undefined || owed !== undefined;
  },
});
