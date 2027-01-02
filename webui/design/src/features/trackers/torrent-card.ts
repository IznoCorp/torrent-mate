// A torrent's card: one entry of the download client, drawn as a media card.
//
// THE MEDIA CARD'S OWN ANATOMY AND TAPS (§ 12, one card, one behaviour): the
// poster opens the medium's sheet, the body opens the torrent's bottom panel,
// and an entry no medium is linked to wears the folder, which opens the panel
// too. The name is said WHOLE on the first line — a release name has no space to
// break at, and half of one is a riddle — so the medium's title is left to the
// poster, which carries it.
//
// WHAT THE ENTRY SAYS OF ITS TRANSFER is one of three states (the operator's Q1):
// its volumes by default, a bar and the download rate while it downloads, the
// upload rate alone while it sends. A figure the client does not give is said
// unknown, never drawn as zero.
import { heldRights } from "../../lib/account";
import i18next from "i18next";
import { icons } from "../../lib/shell-doors";
import { posterArtwork } from "../../lib/engine-drawing";
import { cardMarkup, type CardMark } from "../../ui/card-markup";
import { posterArtworkMarkup } from "../../ui/poster";
import { swipeRowMarkup } from "../../ui/rows";
import { escapeMarkup } from "../../ui/markup";
import { sheetLinkAttributes, providerAddress } from "../../lib/held-identity";
import { svgIcon } from "../../lib/markup-text";
import { notAskedSaid } from "../../lib/not-asked";
import { withheldChip } from "../../lib/replacement-withheld";
import type { LegendEntry } from "../../ui/legend";
import { swipeAction, type ChipTone, type LegendTone } from "../../ui/variants";
import { rateOf, sizeOf, written } from "../../lib/byte-size";
import { dayOf } from "./format";
import { pageNow, stampOf } from "../../lib/clock";
import { bindsEntry, entryKey, type Download, type Obligation, type Tracker } from "./queries";
import { isComplete, isSearchable, trackerOffBy } from "./cross-seed-state";
import { stateOf } from "./obligation-state";
import { isRatioUnfinished, isUnfinished } from "./ratio-unfinished";
import { trackerName } from "../../lib/tracker-name";

/** The tone each of the client's states wears — the legend reads the same map. */
export const STATE_TONE: Readonly<Record<Download["state"], ChipTone>> = {
  downloading: "info",
  seeding: "success",
  stalled: "warning",
  errored: "danger",
  missing: "danger",
  paused: "neutral",
  queued: "neutral",
  in_client: "neutral",
};

/**
 * The origin dot: the original grab, a cross-seed of the same files, a grab kept
 * for seeding only and never filed (row 866), a torrent
 * this application created from them and published there — « publié par vous »,
 * its own colour (round 11 OPEN 5 = B) — or the same torrent while the tracker
 * only keeps it as a draft (K7-G18). Keyed by the value the card's
 * `data-origin` carries, each with the word the card says.
 */
export const ORIGIN_MARK: Readonly<Record<Download["provenance"], {
  value: string; tone: "info" | "waiting" | "upcoming" | "neutral" | "success"; word: string; line?: string;
}>> = {
  downloaded: { value: "origin", tone: "info", word: "origin" },
  crossSeed: { value: "cross", tone: "waiting", word: "crossSeed" },
  // GRABBED HERE, THEN KEPT FOR SEEDING ONLY (row 866): never filed — its panel line says so whole.
  seedOnly: { value: "seed-only", tone: "success", word: "seedOnly", line: "seedOnlyLine" },
  // KEPT BY RWK, for the ratio alone: no medium, never filed.
  ratio: { value: "ratio", tone: "success", word: "ratioKept", line: "ratioKeptLine" },
  published: { value: "published", tone: "upcoming", word: "published" },
  draft: { value: "draft", tone: "neutral", word: "draft" },
};

/** One colour code a card draws: a chip or a dot, its tone, and what it means. */
export type Code = { kind: "chip" | "dot"; tone: LegendTone; word: string };

/** A mark, and — when its label carries a date — the word its legend entry says. */
type MarkWithWord = CardMark & { word?: string };

/** What an entry's transfer says: which of the three states, and its words. */
export type Transfer = { mode: "downloading" | "uploading" | "volumes"; text: string; isKnown: boolean };

/**
 * The obligation one entry owes on its own tracker.
 *
 * @param entry The download client's entry.
 * @param obligations Every obligation.
 * @returns The obligation, or undefined when the entry owes none.
 */
export function owedBy(entry: Download, obligations: Obligation[]): Obligation | undefined {
  return obligations.find((obligation) => bindsEntry(obligation, entry));
}

/**
 * The season and the episode an entry carries.
 *
 * @param entry The download client's entry.
 * @returns The episode's code, or an empty string for a movie.
 */
export function episodeCode(entry: Download): string {
  const twoDigits = (value: number) => String(value).padStart(2, "0");
  if (entry.season === null) return "";
  return entry.episode === null ? `S${twoDigits(entry.season)}` : `S${twoDigits(entry.season)}E${twoDigits(entry.episode)}`;
}

/**
 * What an entry's transfer says.
 *
 * @param entry The download client's entry.
 * @returns While it downloads, its download rate; while it sends, its upload
 *     rate; otherwise what it received and sent — each unknown said so.
 */
export function transferOf(entry: Download): Transfer {
  const say = (key: string, values: Record<string, string> = {}) => i18next.t(`screens.torrents.${key}`, values);
  if (entry.state === "downloading") {
    return {
      mode: "downloading",
      isKnown: entry.downloadRate !== null,
      text: entry.downloadRate === null ? say("rateUnknown") : say("downloadRate", { rate: rateOf(entry.downloadRate) }),
    };
  }
  // SENDING IS A RATE ABOVE ZERO: a seed nobody asks for is at rest.
  if (entry.uploadRate !== null && entry.uploadRate > 0) {
    return { mode: "uploading", isKnown: true, text: say("uploadRate", { rate: rateOf(entry.uploadRate) }) };
  }
  if (entry.downloadedBytes === null || entry.uploadedBytes === null) {
    return { mode: "volumes", isKnown: false, text: say("volumesUnknown") };
  }
  return {
    mode: "volumes",
    isKnown: true,
    text: say("volumes", { downloaded: sizeOf(entry.downloadedBytes), uploaded: sizeOf(entry.uploadedBytes) }),
  };
}

/**
 * The entry's popularity: the sources the swarm counts, or « unknown » — never 0,
 * which says a dead swarm.
 *
 * @param entry The download client's entry.
 * @returns The popularity in words.
 */
export function sourcesOf(entry: Download): string {
  return entry.swarmSeeds === null
    ? i18next.t("screens.torrents.sourcesUnknown")
    : i18next.t("screens.torrents.sources", { count: entry.swarmSeeds });
}

/**
 * Why the client refuses the entry, in the reader's language: the code's words, never the
 * client's own text (which the backend does not serve).
 *
 * @param entry The download client's entry.
 * @returns The reason in words, `null` when the client does not refuse it.
 */
export function errorOf(entry: Download): string | null {
  return entry.errorCode === null ? null : i18next.t(`screens.torrents.errorReasons.${entry.errorCode}`);
}

/**
 * That the entry holds another film or show than the one it was taken for, as Acquisition says it of the request.
 *
 * @param entry The download client's entry.
 * @returns The sentence, naming what was asked for; null when nothing contradicts it.
 */
export function notAskedOf(entry: Download): string | null {
  return notAskedSaid(entry.kind, entry.askedFor);
}

/**
 * The panel address of one entry: its hash and the tracker it runs on, if any.
 *
 * @param entry The download client's entry.
 * @returns The address the body and the folder open.
 */
export function torrentPanelAddress(entry: Download): string {
  return `torrent:${entryKey(entry)}`;
}

/**
 * The marks an entry wears: its origin, its tracker, its obligation, its deadline.
 *
 * @param entry The download client's entry.
 * @param obligation The obligation it owes, when it owes one.
 * @param breached Whether the page's alert reads its obligation broken.
 * @returns The marks, in the order they are read.
 */
function marksOf(entry: Download, obligation: Obligation | undefined, breached: boolean): MarkWithWord[] {
  const say = (key: string, values: Record<string, string> = {}) => i18next.t(`screens.torrents.${key}`, values);
  // RUNNING OR MET AS THE SERVER JUDGES IT, the panel's own reading (`obligation-state.ts`): never a test of
  // the card's own on `satisfiedAt`, which a row met since a stricter rule bound it is served without (row 1005).
  const state = obligation === undefined ? undefined : stateOf(obligation);
  // RUNNING: nothing has closed it — neither met, nor broken, nor released.
  const running = state === "running" && !isRatioUnfinished(entry);
  // MET AND STILL SEEDING: the entry kept going past its own requirement.
  const done = state === "met";
  const origin = ORIGIN_MARK[entry.provenance];
  const marks: MarkWithWord[] = [
    {
      label: say(origin.word),
      dot: origin.tone,
      attributes: { "data-part": "torrents/origin", "data-origin": origin.value },
    },
    // NO TRACKER, NO MARK: an entry on none of the configured ones names none.
    ...(entry.tracker === null ? [] : [{ label: trackerName(entry.tracker), attributes: { "data-part": "torrents/tracker" } }]),
  ];
  // A RELEASE TAKEN FREELEECH says so: the tracker's own statement at the grab's search, never a guess.
  if (entry.freeleech === true) {
    marks.push({ label: say("freeleechTaken"), tone: "success", attributes: { "data-part": "torrents/freeleech" } });
  }
  // A DEAD DOWNLOAD WHOSE REPLACEMENT THE RESWITCH HOLDS BACK says so (row 954): the cause and the date are the sheet's.
  if (entry.replacementWithheld) {
    marks.push({
      label: withheldChip(), word: withheldChip(), tone: "warning",
      attributes: { "data-part": "torrents/replacement-withheld" },
    });
  }
  if (running) {
    marks.push({ label: say("obligationOpen"), tone: "info", attributes: { "data-part": "torrents/obligation-open" } });
  }
  // A CROSS-SEED OWES NOTHING and says where it comes from, in one chip: no obligation word beside it. The
  // original's title is the panel's (§ 19 point 2).
  const source = obligation?.crossSeedOf;
  if (source || entry.deadlineState === "nothingOwed") {
    marks.push({
      label: source?.tracker ? say("crossSeedFrom", { tracker: trackerName(source.tracker) }) : say("crossSeedChip"),
      word: say("legendNothingOwed"),
      tone: "waiting",
      attributes: {
        "data-part": "torrents/obligation-origin",
        ...(source ? { "data-origin-entry": source.infoHash } : {}),
      },
    });
  }
  // AN ORIGIN SAYS WHERE IT CROSS-SEEDS, as the server counts its pairs; its panel says each one.
  if (entry.crossSeed !== null && entry.crossSeed.pairs.length > 0) {
    const active = entry.crossSeed.pairs.filter((pair) => pair.state === "active").length;
    marks.push({
      label: active === 0 ? say("crossSeedNone") : i18next.t("screens.torrents.crossSeedActive", { count: active }),
      attributes: { "data-part": "torrents/cross-seed-summary", "data-active": String(active) },
    });
  }
  // BROKEN, THE TORRENT STILL HERE: the alert's own reading, never recomputed on
  // the card — « en infraction », never « rompue », which names the torrent gone.
  if (breached) {
    marks.push({
      label: say("obligationBreached", { date: obligation?.breachedAt ? dayOf(obligation.breachedAt) : "" }),
      word: say("legendBreached"),
      tone: "danger",
      attributes: { "data-part": "torrents/obligation-breached" },
    });
  }
  if (done) {
    marks.push({ label: say("obligationDone"), tone: "success", attributes: { "data-part": "torrents/obligation-done" } });
  }
  // MET, BROKEN OR RELEASED: the obligation's own mark says it, with its date — no second word for it.
  const deadline = isRatioUnfinished(entry) ? null : deadlineOf(entry);
  if (deadline !== null) {
    marks.push({
      // THE PANEL'S LINE CARRIES « ÉCHÉANCE » AS ITS LABEL; the card's mark says it itself.
      label: deadlineReached(entry) ? say("deadlineReached")
        : deadline.date === null ? deadline.words : say("deadline", { date: deadline.date }),
      attributes: { "data-part": "torrents/deadline", "data-deadline-state": entry.deadlineState },
    });
  }
  return marks;
}

/** How near a deadline says its hour beside its day: two days. */
const HOUR_SAID_WITHIN_MS = 48 * 3600 * 1000;

/**
 * Whether an entry's dated deadline has passed while its obligation still stands.
 *
 * THE SERVER CLOSES AN OBLIGATION ON ITS NEXT READING, never at the deadline's second: in between, a date in the past
 * read as a debt still running until then (played on dev, 2026-12-26).
 *
 * @param entry The download client's entry.
 * @param now The moment it is read at.
 * @returns True when it has.
 */
export function deadlineReached(entry: Download, now: Date = pageNow()): boolean {
  return entry.deadlineState === "dated" && entry.deadline !== null && entry.deadline * 1000 <= now.getTime();
}

/** The states whose obligation is closed: its own line or mark already says it, with its date. */
const CLOSED_DEADLINES: ReadonlySet<Download["deadlineState"]> = new Set(["met", "breached", "released", "nothingOwed"]);

/**
 * What an entry's deadline says, as the server states it — a missing date is never read as
 * nothing owed: unknown is said unknown, and only a closed obligation says nothing here.
 *
 * @param entry The download client's entry.
 * @param now The moment it is read at: the page's clock, frozen with the mock layer, so a seeded deadline
 *   says its hour or not whatever day it is drawn.
 * @returns Its day when the deadline is dated and to come, its hour with it within two days, else the words of its state; `null` when its
 *   obligation is closed (met, broken or released), which its obligation's own line says.
 */
export function deadlineOf(entry: Download, now: Date = pageNow()): { date: string | null; words: string } | null {
  if (CLOSED_DEADLINES.has(entry.deadlineState)) return null;
  if (deadlineReached(entry, now)) return { date: null, words: i18next.t("screens.torrents.panel.deadlineReached") };
  if (entry.deadlineState === "dated" && entry.deadline !== null) {
    // WITHIN TWO DAYS THE HOUR IS SAID: « le 26 décembre » over a deadline of today left its hour to the
    // deletion dialog alone (preprod reading, 2026-12-26). Further off, the day is the whole of it.
    const near = entry.deadline * 1000 - now.getTime() < HOUR_SAID_WITHIN_MS;
    const date = near ? stampOf(entry.deadline) : dayOf(entry.deadline);
    return { date, words: date };
  }
  // A DATE THE SERVER SERVED NONE FOR is unknown, never « dated » with no day.
  const state = entry.deadlineState === "dated" ? "seedTimeUnknown" : entry.deadlineState;
  return {
    date: null,
    words: i18next.t(`screens.torrents.deadlineStates.${state}`, { tracker: entry.rulesTracker ?? "" }),
  };
}

/**
 * The colour codes one entry's card draws — the card and the legend read this
 * one derivation, so a colour drawn without its legend entry cannot happen.
 *
 * @param entry The download client's entry.
 * @param obligation The obligation it owes, when it owes one.
 * @param breached Whether the page's alert reads its obligation broken.
 * @returns The codes, the state's chip first.
 */
export function codesOf(entry: Download, obligation: Obligation | undefined, breached: boolean): Code[] {
  const state: Code = {
    kind: "chip", tone: STATE_TONE[entry.state], word: i18next.t(`screens.torrents.states.${entry.state}`),
  };
  return [state, ...marksOf(entry, obligation, breached).flatMap((mark): Code[] =>
    mark.dot !== undefined ? [{ kind: "dot", tone: mark.dot as LegendTone, word: mark.word ?? mark.label }]
      : mark.tone !== undefined ? [{ kind: "chip", tone: mark.tone as LegendTone, word: mark.word ?? mark.label }]
        : [])];
}

/**
 * A legend's entries for the codes a list draws: one per TONE, in the order
 * first drawn, saying every meaning that colour carries there — a dot and a chip
 * of one colour are one swatch, never two a reader must tell apart.
 *
 * @param codes Every code the list draws.
 * @returns The entries.
 */
export function legendOf(codes: readonly Code[]): LegendEntry[] {
  const entries = new Map<string, { tone: LegendTone; words: string[] }>();
  for (const code of codes) {
    const key = code.tone;
    const entry = entries.get(key) ?? { tone: code.tone, words: [] };
    if (!entry.words.includes(code.word)) entry.words.push(code.word);
    entries.set(key, entry);
  }
  return [...entries].map(([key, entry]) => ({ key, tone: entry.tone, label: entry.words.join(" · ") }));
}

/**
 * One entry's card, in its swipe row, in the row that names the entry.
 *
 * TRAVEL LEFT UNCOVERS « Retirer », and its tap is the panel's own removal: it
 * opens the confirmation, never removes by itself. TRAVEL RIGHT uncovers
 * « Chercher », a cross-seed search, on an origin with a pair to search.
 *
 * @param entry The download client's entry.
 * @param obligation The obligation it owes, when it owes one.
 * @param breached Whether the page's alert reads its obligation broken.
 * @param trackerOf A tracker as `/api/v1/trackers` answers it, or undefined while
 *     unread (§ 17 point 1): a pair on a tracker off, down or whose cross-seed
 *     switch is off offers no search here, nor any pair while the engine is off.
 * @returns The item's markup.
 */
export function torrentItemMarkup(
  entry: Download, obligation: Obligation | undefined, breached: boolean, trackerOf: (tracker: string) => Tracker | undefined,
): string {
  const say = (key: string, values: Record<string, string> = {}) => i18next.t(`screens.torrents.${key}`, values);
  const panelAddress = torrentPanelAddress(entry);
  const transfer = transferOf(entry);
  const linked = providerAddress(entry.ids, entry.kind) !== null;
  const notAsked = notAskedOf(entry);
  const card = cardMarkup({
    title: entry.name,
    // A TORRENT'S LINES ARE FEW AND ITS CARD HAS NO FOOT: they stand in the middle, never over a band.
    centred: true,
    // french-ok: the non-medium marker the card contract reads, a contract value
    attributes: linked ? {} : { "data-nonmedia": "dossier" },
    side: linked
      ? {
          poster: posterArtworkMarkup(posterArtwork(icons, entry.poster, entry.title, entry.kind)),
          attributes: { "aria-label": i18next.t("surfaces.card.sheetOf", { title: entry.title }), "data-mediasheet": entry.title, ...sheetLinkAttributes(entry.ids, entry.kind) },
        }
      : {
          folderIcon: icons.folder,
          folderLabel: i18next.t("surfaces.card.folder"),
          attributes: { "aria-label": i18next.t("surfaces.card.folderActions", { title: entry.name }), "data-panel": panelAddress },
        },
    body: { "data-panel": panelAddress },
    chip: { tone: STATE_TONE[entry.state], label: say(`states.${entry.state}`) },
    details: [
      { label: sizeOf(entry.sizeBytes), attributes: { "data-part": "torrents/size" } },
      {
        label: i18next.t("screens.trackers.ratio", { ratio: written(entry.ratio, 2) }),
        attributes: { "data-part": "torrents/ratio" },
      },
    ],
    // WHILE IT IS NOT WHOLE, whatever the client does with it: a stalled one said no percent.
    progress: isUnfinished(entry)
      ? { value: entry.progress, label: say("progress", { percent: written(entry.progress * 100, 0) }) }
      : undefined,
    notes: [
      // WHY THE CLIENT REFUSES IT, in the reader's language (the code's words), before anything else.
      ...(entry.errorCode === null ? [] : [{ label: errorOf(entry)!, attributes: { "data-part": "torrents/error" } }]),
      // THE FILM TAKEN IN PLACE OF ANOTHER says so where its removal is offered, not on the request's card alone.
      ...(notAsked === null ? [] : [{ label: notAsked, attributes: { "data-part": "torrents/not-asked" } }]),
      // A FIGURE THAT IS NOT KNOWN is its panel's to say: three « inconnu » filled a phone's card.
      ...(transfer.isKnown
        ? [{ label: transfer.text, attributes: { "data-part": "torrents/transfer", "data-transfer": transfer.mode } }] : []),
      ...(entry.swarmSeeds === null ? [] : [{ label: sourcesOf(entry), attributes: { "data-part": "torrents/sources" } }]),
      ...(entry.addedAt === null ? []
        : [{ label: say("added", { date: dayOf(entry.addedAt) }), attributes: { "data-part": "torrents/added" } }]),
    ],
    marks: marksOf(entry, obligation, breached),
  });
  const remove = `<button class="${swipeAction({ tone: "remove" })}" data-part="swipe/action" data-action="remove" data-swipeact="remove" data-torrent-remove="${escapeMarkup(entryKey(entry))}">${svgIcon(icons.trash)}${escapeMarkup(say("swipeRemove"))}</button>`;
  // THE LEFT DRAWER IS THE ROW'S ONE « FOR » ACTION (L16-bis § 1.6): a cross-seed
  // search on an origin, over every pair the engine would act on — drawn only
  // when there is one; nothing is drawn that does nothing.
  const searchable = entry.crossSeed !== null
    && entry.crossSeed.pairs.some((pair) => {
      const tracker = trackerOf(pair.tracker);
      return isSearchable(pair, entry.crossSeed?.titleExcluded ?? false, isComplete(entry),
        tracker?.crossSeed.enabled ?? true, trackerOffBy(tracker) === null, tracker?.crossSeed.engineEnabled ?? true);
    });
  const search = searchable
    ? `<button class="${swipeAction({ tone: "resume" })}" data-part="swipe/action" data-action="cross-seed-search" data-swipeact="cross-seed-search" data-cross-seed-search-all="${escapeMarkup(entry.infoHash)}">${svgIcon(icons.search)}${escapeMarkup(say("swipeSearch"))}</button>`
    : undefined;
  // THE SWIPE REMOVES AND SEARCHES, both writes, so it is offered to an account
  // that may (`trackers.control`).
  const row = heldRights().holds("trackers.control") ? swipeRowMarkup(card, remove, search) : card;
  return `<div data-part="torrents/row" data-entry="${escapeMarkup(entry.infoHash)}" data-tracker="${escapeMarkup(entry.tracker ?? "")}">${row}</div>`;
}
