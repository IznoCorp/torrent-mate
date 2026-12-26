// The named states of the « Trackers » page.
//
// Each entry is `[id, label, run]`: the id is what `window.__go(id)` takes and
// what the oracle's reference names, the label says the state in words, and
// `run` builds the state. The driver resets the interface before every state,
// so an entry pins only what its state means to show.
import { applyState, type NamedState } from "../drive";
import { openRemoveConfirm } from "../../features/trackers/remove-verb";
import { owed } from "../owed";
import type { Schemas } from "../../lib/contract-schemas";

// How long a fold waits for the entry it sits in to be drawn before a finger opens it.
const OPEN_AFTER = 300;
// The settings catalogue's address, the one Réglages and the switch read.
const SETTINGS_ADDRESS = "/api/v1/config/schema";
// Long enough that a read held back is still in flight when the state is measured.
const HELD_BACK = 60000;
// The page's three reads, by operation and by the address its cache keys on.
const PAGE_READS: [string, string][] = [
  ["readTrackers", "/api/v1/trackers"],
  ["readDownloads", "/api/v1/acquisition/downloads"],
  ["readObligations", "/api/v1/acquisition/obligations"],
];

/**
 * Sets every read of the page to one outcome, its cached answer dropped so the
 * page asks again.
 *
 * @param outcome Held back, or answered with a failure.
 */
function poseReads(
  outcome: { latencyMilliseconds: number } | { status: number },
): void {
  window.__mocks?.reset();
  dropReads();
  for (const [operation, address] of PAGE_READS) {
    window.__mocks?.setOperationOutcome(operation, outcome);
    window.__queries?.removeQueries({ queryKey: [address] });
  }
}

// THE ENTRIES THE CARD'S STATES ARE POSED ON, each a real seed entry.
const SEEDING_ENTRY = "66e23ab395c438b7db4f7c855bd451d8bb1f0046";
const SEASON_ENTRY = "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb";
const NO_ARTWORK_ENTRY = "0ff265e478d97d9eae4d1cabd13748e23b9e6cba";
const DOWNLOADING_ENTRY = "c44e8cd75bec37a8337175c6580e85d4e2079da3";
const CROSS_SEED = "7c1e0b2f95c438b7db4f7c855bd451d8bb1f0046";
// Ted Lasso's entry, the one a removal by hand is posed on.
const EXTERNAL_ENTRY = "e1af6819d9e3159e0aa191b534b6a66af4344788";
// The longest release name `acquire.db` holds (132 characters), a real name.
const LONG_NAME =
  "Stuart.Fails.to.Save.the.Universe.S01E07.Spoiler.Dexys.Midnight.Runners.Get.a.Royalty.Payment.MULTi.1080p.WEB.SDR.EAC3.5.1.x265-BYOR";
// A seconds' day, to date what the client added.
const DAY = 86400;
// Row 954: A DEAD DOWNLOAD whose replacement the reswitch holds back — every incomplete download stalled together,
// the run begun two days ago, the cause last read ten minutes ago. Dated against the reader's clock, as the server does.
const WITHHELD_SINCE_DAYS = 2;
const WITHHELD_READ_MINUTES_AGO = 10;
const MINUTE = 60;

/** The record the server serves for a download whose replacement is held back. */
function heldBack(): Schemas["ReplacementWithheld"] {
  const now = Math.floor(Date.now() / 1000);
  return { reason: "all_stalled", since: now - WITHHELD_SINCE_DAYS * DAY, readAt: now - WITHHELD_READ_MINUTES_AGO * MINUTE };
}
/** The invented entry as a dead download: stalled part-way, its replacement held back. */
const DEAD_DOWNLOAD = (): Partial<Schemas["Download"]> => ({
  state: "stalled", progress: 0.34, deadlineState: "met", replacementWithheld: heldBack(),
});
// An invented release name of 132 characters, to hold the chip beside a name that fills the card.
const LONG_INVENTED_NAME =
  "Harbor.Lights.S01E03.The.Night.Shift.Keeps.Its.Own.Counsels.While.The.Lighthouse.Keeper.Learned.MULTi.1080p.WEB.EAC3.5.1.x265-NOBODY";
// THE CLIENT'S FIGURES, COMPOSED: its one read was never taken, so a state that
// needs them poses them — President Curtis complete, sent at its own ratio.
const SEEDING_SIZE = 803859794;
const FIGURES = {
  addedAt: 1790860805 - 7 * DAY,
  swarmSeeds: 12,
  swarmLeechers: 3,
  downloadedBytes: SEEDING_SIZE,
  uploadedBytes: Math.round(SEEDING_SIZE * 0.42),
  downloadRate: 0,
  uploadRate: 0,
};
// An upload under way: 303 Kio/s.
const UPLOAD_RATE = 310000;
// Les Zinzins de l'Espace downloading, a third received, at 2,3 Mio/s — composed.
const DOWNLOADING_SIZE = 1200000000;
const DOWNLOADING = {
  addedAt: 1790860805 - DAY,
  swarmSeeds: 8,
  swarmLeechers: 14,
  downloadedBytes: Math.round(DOWNLOADING_SIZE * 0.34),
  uploadedBytes: 0,
  downloadRate: 2400000,
  uploadRate: 0,
};
// A film's entry, posed on a real entry: a film of the library, its sheet and its
// poster real, its release name composed.
const FILM = {
  kind: "movie" as const,
  title: "On l'appelait Robin des Bois",
  name: "On.l.appelait.Robin.des.Bois.2026.MULTi.1080p.WEB.H264",
  season: null,
  episode: null,
  ids: { tmdb: "1284465", imdb: "tt32273171" },
  poster: "assets/posters/91d3af04.webp",
};
// AN UNLINKED ENTRY, posed on a real one: the real undecided folder the
// arbitration queue holds, no medium linked, its folder the path to resolution.
const UNLINKED_FOLDER = "Backrooms.2026.MULTi.2160p.WEB-DL";
const UNLINKED = {
  kind: "movie" as const,
  title: "Backrooms",
  name: UNLINKED_FOLDER,
  season: null,
  episode: null,
  ids: null,
  poster: null,
  folder: UNLINKED_FOLDER,
};
// AN INVENTED ENTRY, posed on a seed entry for the deadline's states: no real title, tracker nor
// figure — its tracker is not one the seeds hold, so no seeded obligation is read as its own.
const INVENTED_TRACKER = "rivertrack";
// Its own hash, so no seeded cross-seed pair (each named by a real tracker) is read as its own.
const INVENTED_HASH = "f00dfacef00dfacef00dfacef00dfacef00dface";
const INVENTED_FOLDER = "Harbor.Lights.S01E03.1080p.WEB";
const INVENTED = {
  infoHash: INVENTED_HASH,
  kind: "episode" as const,
  title: "Harbor Lights",
  name: INVENTED_FOLDER,
  season: 1,
  episode: 3,
  ids: null,
  poster: null,
  folder: INVENTED_FOLDER,
  tracker: INVENTED_TRACKER,
  sizeBytes: 1500000000,
  ratio: 1.3,
  deadline: null,
  rulesTracker: null,
};
// Each deadline state with a sentence, as the server serves it: the state's id part and the fields.
const DEADLINE_STATES: [string, string, Partial<Schemas["Download"]>][] = [
  ["owed-undated", "partage dû, échéance non enregistrée", { deadlineState: "owedUndated" }],
  [
    "rules-unwritten",
    "règles de partage du tracker non renseignées, le tracker nommé",
    { deadlineState: "rulesUnwritten", rulesTracker: INVENTED_TRACKER },
  ],
  ["rules-unknown", "règles de partage inconnues", { deadlineState: "rulesUnknown" }],
  ["seed-time-unknown", "échéance inconnue", { deadlineState: "seedTimeUnknown" }],
];
// Row 907: the invented entry owing a running obligation to its invented tracker, under each rule a
// ratio line depends on — invented figures (floor 1.0, 72 h owed, 0.6 and 40 h read).
const RATIO_RULES: [string, string, Schemas["Obligation"]["seedRule"], number | null][] = [
  ["time-or-ratio", "un ratio la libère : la ligne dit sa marge", "time_or_ratio", 1.1],
  ["time-only", "le temps seul la libère : aucune ligne de ratio", "time_only", null],
];
// Row 960: the invented entry's obligation judged under the stricter of the rule written on it and its
// tracker's today — invented figures. Each case: its id part, its words, the binding floors, the rule shown,
// the written and today's rules, and what the sweep stamped and read.
type RuleCase = [string, string, Partial<Schemas["Obligation"]>];
const LOOSE_RULE = { seedRule: "time_or_ratio", minimumRatio: 0, minimumSeedTimeSeconds: 72 * 3600 } as const;
const STRICT_RULE = { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 72 * 3600 } as const;
const HALF_RULE = { ...STRICT_RULE, minimumRatio: 0.5 } as const;
const LONG_LOOSE_RULE = { ...LOOSE_RULE, minimumSeedTimeSeconds: 96 * 3600 } as const;
const RULE_CASES: RuleCase[] = [
  [
    "today-stricter",
    "atteinte autrefois sous la règle écrite à l'ajout (ratio 0,0), en cours sous celle d'aujourd'hui (ratio 1,0)",
    {
      ...STRICT_RULE, requiredRatio: 1.1, ruleShown: "today", writtenRule: LOOSE_RULE, todayRule: STRICT_RULE,
      metEarlierAt: 1790700000, observedRatio: 0.36, accumulatedSeedTimeSeconds: 46 * 3600,
    },
  ],
  [
    "written-stricter",
    "la règle écrite à l'ajout (ratio 1,0) plus stricte que celle d'aujourd'hui (ratio 0,5)",
    {
      ...STRICT_RULE, requiredRatio: 1.1, ruleShown: "written", writtenRule: STRICT_RULE, todayRule: HALF_RULE,
      metEarlierAt: null, observedRatio: 0.6, accumulatedSeedTimeSeconds: 40 * 3600,
    },
  ],
  [
    "mixed",
    "chacune plus stricte sur un plancher : 96 h écrites à l'ajout, ratio 1,0 aujourd'hui",
    {
      ...STRICT_RULE, minimumSeedTimeSeconds: 96 * 3600, requiredRatio: 1.1, ruleShown: "mixed",
      writtenRule: LONG_LOOSE_RULE, todayRule: STRICT_RULE, metEarlierAt: null, observedRatio: 0.6,
      accumulatedSeedTimeSeconds: 40 * 3600,
    },
  ],
  [
    "met-since",
    "atteinte depuis sous la règle d'aujourd'hui, par le ratio, sans l'ancienne date",
    {
      ...STRICT_RULE, requiredRatio: 1.1, ruleShown: "today", writtenRule: LOOSE_RULE, todayRule: STRICT_RULE,
      metEarlierAt: null, satisfiedAt: null, satisfiedBy: "ratio", observedRatio: 1.2, accumulatedSeedTimeSeconds: 50 * 3600,
    },
  ],
];
// Row 1005: the invented entry's obligation as the server serves it in each shape that reads « en cours » or
// « terminée », so the list card and the panel are read saying ONE state — invented figures (floor 1.0, 72 h
// owed, 0.28 and 71.68 h read: the hours a card must floor, never round up to the due). The deadline a card is served beside it is `met` (no date) once met, else dated.
type ObligationCase = [string, string, Partial<Schemas["Obligation"]>];
const OBLIGATION_READ = {
  ...STRICT_RULE, requiredRatio: 1.1, ruleShown: "today", writtenRule: LOOSE_RULE, todayRule: STRICT_RULE,
  metEarlierAt: null, satisfiedAt: null, satisfiedBy: null, observedRatio: 0.28, accumulatedSeedTimeSeconds: 258048,
} as const;
const OBLIGATION_CASES: ObligationCase[] = [
  ["owed", "en cours : rien n'est atteint", {}],
  ["met-seed-time", "atteinte par le temps de partage, servie SANS date (satisfiedAt nul)", { satisfiedBy: "seedTime", accumulatedSeedTimeSeconds: 80 * 3600 }],
  ["met-ratio", "atteinte par le ratio, servie SANS date (satisfiedAt nul)", { satisfiedBy: "ratio", observedRatio: 1.2, accumulatedSeedTimeSeconds: 50 * 3600 }],
  ["met-earlier", "atteinte autrefois sous la règle écrite à l'ajout, due de nouveau", { metEarlierAt: 1790700000 }],
];
// Row 1019: the invented entry's obligation whose tracker's rules are NOT WRITTEN, as the server serves the
// pair — `seedRule` unknown, floors 0, no ratio that frees it, nothing read — beside the entry's own deadline
// state, `rulesUnwritten` naming the tracker with no date (`_deadline_state`). The two fields are posed
// together, as the server serves them; invented figures.
const UNWRITTEN_RULE = { seedRule: "unknown", minimumRatio: 0, minimumSeedTimeSeconds: 0 } as const;
const UNWRITTEN_OBLIGATION = {
  infoHash: INVENTED_HASH, sourceTracker: INVENTED_TRACKER, ...UNWRITTEN_RULE, requiredRatio: null,
  ruleShown: "same", writtenRule: UNWRITTEN_RULE, todayRule: null, metEarlierAt: null, observedRatio: null,
  accumulatedSeedTimeSeconds: null, hitAndRunCount: null,
} as const;
const UNWRITTEN_DEADLINE = { deadlineState: "rulesUnwritten", rulesTracker: INVENTED_TRACKER, deadline: null } as const;
// How far a finger drags a card to rest it open on its right drawer.
const SWIPE_TRAVEL = 160;

/**
 * Poses what one entry shows and leaves it alone in the client, then lands on
 * the « Torrents » tab: the card IS the state.
 *
 * @param infoHash The entry.
 * @param fields What the entry is given, beyond its seed.
 */
function oneCard(
  infoHash: string,
  fields: Parameters<NonNullable<typeof window.__mocks>["poseEntry"]>[1],
): void {
  window.__mocks?.reset();
  dropReads();
  window.__mocks?.poseEntry(infoHash, fields);
  window.__mocks?.poseOneEntry(infoHash);
  applyState({ page: "trackers", trackersTab: "torrents", phase: "ready" });
}

/**
 * Poses the invented entry over a seed entry, alone in the client, and lands on the « Torrents » tab.
 *
 * @param fields What its deadline is, as the server serves it.
 * @param owes What it owes, posed before the screen reads: none when omitted.
 */
function inventedCard(fields: Partial<Schemas["Download"]>, owes?: () => void): void {
  window.__mocks?.reset();
  dropReads();
  window.__mocks?.poseEntry(SEEDING_ENTRY, { ...INVENTED, ...fields });
  window.__mocks?.poseOneEntry(INVENTED_HASH);
  owes?.();
  applyState({ page: "trackers", trackersTab: "torrents", phase: "ready" });
}

/**
 * Opens one entry's panel, as a tap on its card's body does.
 *
 * @param infoHash The entry.
 * @param tracker The tracker it runs on.
 */
function openTorrentPanel(infoHash: string, tracker: string): void {
  window.__panel.produce("torrent", `${infoHash}:${tracker}`);
}

/** The page's reads, forgotten: the next render asks again and reads what is posed. */
function dropReads(): void {
  for (const [, address] of PAGE_READS)
    window.__queries?.removeQueries({ queryKey: [address] });
  // AND THE SETTINGS the switch writes, which a state before may have moved.
  window.__queries?.removeQueries({ queryKey: [SETTINGS_ADDRESS] });
}

// THE ENTRY A REMOVAL THAT KEEPS ITS FILES IS POSED ON: American Dad!, owing nothing once met.
const KEPT_ENTRY = "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb";
// How long after the confirmation opens a finger confirms it.
const CONFIRM_AFTER = 600;

/**
 * Removes an entry with its files asked to go, the server answering them kept for *reasons*: the
 * confirmation is opened, then confirmed as a finger does, and the toast says what the answer said.
 *
 * @param reasons The reasons the answer gives.
 */
function removeKeeping(reasons: ("library" | "shared" | "outsideSandbox")[]): void {
  window.__mocks?.reset();
  dropReads();
  window.__mocks?.poseKeptBecause(reasons);
  applyState({ page: "trackers", trackersTab: "torrents", phase: "ready" });
  openRemoveConfirm(KEPT_ENTRY, "c411");
  owed(() => {
    const buttons = document.querySelectorAll<HTMLElement>(
      '[data-part="dialog"][data-open] [data-part="dialog/button"][data-tone="danger"]',
    );
    buttons[0]?.click();
  }, CONFIRM_AFTER);
}

/** Drags the first card left by a finger's travel, once drawn, so its right drawer rests open. */
function swipeFirstCardOpen(): void {
  owed(() => {
    const card = document.querySelector<HTMLElement>(
      '#view [data-part="torrents/row"] [data-part="card"]',
    );
    if (card === null) return;
    const box = card.getBoundingClientRect();
    const y = box.top + box.height / 2;
    const at = (type: string, x: number) =>
      card.dispatchEvent(
        new PointerEvent(type, {
          bubbles: true,
          isPrimary: true,
          clientX: x,
          clientY: y,
          pointerId: 1,
        }),
      );
    at("pointerdown", box.right - 20);
    at("pointermove", box.right - 40);
    at("pointermove", box.right - 20 - SWIPE_TRAVEL);
    at("pointerup", box.right - 20 - SWIPE_TRAVEL);
  }, OPEN_AFTER);
}

/**
 * Leaves one tracker in the roster and lands on the « Trackers » tab: the row IS the state.
 *
 * @param tracker The tracker kept.
 */
function oneTracker(tracker: string): void {
  window.__mocks?.reset();
  dropReads();
  window.__mocks?.poseOneTracker(tracker);
  applyState({ page: "trackers", trackersTab: "trackers", phase: "ready" });
}

/**
 * Turns one tracker's switch as a finger does, once its row is drawn — and, when
 * asked, saves through the save bar.
 *
 * @param tracker The tracker whose switch is turned.
 * @param save Whether the save bar's « Enregistrer » is then pressed.
 */
function turnSwitch(tracker: string, save: boolean): void {
  owed(() => {
    document
      .querySelector<HTMLElement>(`#view [data-tracker-switch="${tracker}"]`)
      ?.click();
    if (save)
      owed(
        () => document.querySelector<HTMLElement>("[data-save]")?.click(),
        OPEN_AFTER,
      );
  }, OPEN_AFTER);
}

/** One tracker left in the configuration, switched off by the operator: posed, shown as such. */
function oneTrackerSwitchedOff(tracker: string): void {
  oneTracker(tracker);
  window.__mocks?.poseSwitchedOff(tracker);
}

/** Poses two broken obligations on c411 whose torrents are gone: a derivation, shown as one. */
function poseTwoBrokenObligations(): void {
  window.__mocks?.reset();
  dropReads();
  window.__mocks?.poseBrokenObligation(
    "0ff265e478d97d9eae4d1cabd13748e23b9e6cba",
  );
  window.__mocks?.poseBrokenObligation(
    "e1af6819d9e3159e0aa191b534b6a66af4344788",
  );
}

export function trackersStates(): NamedState[] {
  return [
    [
      "trackers-page",
      "Trackers — la page, ouverte sur « Torrents » la première fois",
      () => applyState({ page: "trackers", phase: "ready" }),
    ],
    [
      "trackers-page-remembered",
      "Trackers — une seconde visite, « Trackers » ouvert en dernier sur cet appareil",
      () => {
        window.__mocks?.reset();
        dropReads();
        try {
          window.localStorage.setItem("trackers-tab", "trackers");
        } catch {
          // Storage refused: the state still lands on the tab it names.
        }
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "trackers-landing-named",
      "Trackers — « Voir le tracker » d'une carte différée, qui nomme trackers:c411",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          trackersFilter: "c411",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-selector",
      "Torrents — le sélecteur de tracker en tête de liste, sans filtre : « Tous les trackers »",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          trackersFilter: "",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-selector-open",
      "Torrents — le panneau du sélecteur : « Tous les trackers » puis chaque tracker, avec son nombre de torrents",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          trackersFilter: "",
          phase: "ready",
        });
        owed(() => window.__panel.produce("trackers-selector"), OPEN_AFTER);
      },
    ],
    [
      "torrents-legend",
      "Torrents — la légende de chaque code présent : états, origines, obligations (états et obligations POSÉS)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setObligationSatisfied(SEASON_ENTRY);
        window.__mocks?.setObligationBreached(
          "8d51568b1a4f46e1fb7e7b535b52a5203312fc28",
        );
        window.__mocks?.poseEntry("e1af6819d9e3159e0aa191b534b6a66af4344788", {
          state: "paused",
        });
        window.__mocks?.poseEntry(NO_ARTWORK_ENTRY, { state: "stalled" });
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-legend-partial",
      "Torrents — filtrés sur draupnirr.xyz : la légende ne dit que les codes de ce qui est affiché",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          trackersFilter: "draupnirr.xyz",
          phase: "ready",
        });
      },
    ],
    [
      "trackers-loading",
      "Trackers — la page, ses lectures en cours",
      () => {
        poseReads({ latencyMilliseconds: HELD_BACK });
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "trackers-error",
      "Trackers — la page, ses lectures en échec",
      () => {
        poseReads({ status: 500 });
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "trackers-roster",
      "Trackers — un par tracker",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "trackers-roster-empty",
      "Trackers — aucun tracker configuré",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setTrackersEmpty(true);
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "trackers-entry-open",
      "Trackers — le panneau d'un tracker : ses faits, sa politique, ses torrents",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
        owed(() => window.__panel.produce("tracker", "c411"), OPEN_AFTER);
      },
    ],
    [
      "trackers-policy-unset",
      "Trackers — le panneau d'un tracker sans politique",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
        owed(() => window.__panel.produce("tracker", "draupnirr.xyz"), OPEN_AFTER);
      },
    ],
    [
      "trackers-roster-one",
      "Trackers — un seul tracker configuré (les autres retirés, POSÉ)",
      () => oneTracker("c411"),
    ],
    [
      "tracker-active",
      "Trackers — un tracker activé : son interrupteur allumé, ses faits",
      () => oneTracker("c411"),
    ],
    [
      "tracker-off-by-operator",
      "Trackers — v3x.club désactivé par vous, la liste entière (COMPOSÉ, POSÉ)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseSwitchedOff("v3x.club");
        applyState({ page: "trackers", trackersTab: "trackers", phase: "ready" });
      },
    ],
    [
      "trackers-ratio-unknown-reasons",
      "Trackers — des ratios inconnus qui disent pourquoi : c411 sans la portée profile:read, un tracker qui ne publie pas son ratio, lacale éteint (COMPOSÉ, POSÉ)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseRatioUnknown("c411", "keyLacksScope");
        window.__mocks?.poseRatioUnknown("draupnirr.xyz", "notPublished");
        applyState({ page: "trackers", trackersTab: "trackers", phase: "ready" });
      },
    ],
    [
      "tracker-off-by-failure",
      "Trackers — lacale, désactivé après une panne : injoignable (réel, la configuration de l'opérateur ; date COMPOSÉE)",
      () => oneTracker("lacale"),
    ],
    [
      "tracker-reactivate-refused",
      "Trackers — digitalcore.club rallumé puis enregistré : le moteur refuse, ses mots sous la ligne, l'interrupteur éteint (COMPOSÉ)",
      () => {
        oneTracker("digitalcore.club");
        turnSwitch("digitalcore.club", true);
      },
    ],
    [
      "tracker-switch-pending",
      "Trackers — v3x.club rallumé, pas encore enregistré : la barre d'enregistrement levée",
      () => {
        oneTrackerSwitchedOff("v3x.club");
        turnSwitch("v3x.club", false);
      },
    ],
    [
      "tracker-switch-write-failed",
      "Trackers — l'enregistrement de l'interrupteur échoue : dit sous la ligne, la modification toujours en attente",
      () => {
        oneTrackerSwitchedOff("v3x.club");
        window.__mocks?.setOperationOutcome("updateConfigurationFile", {
          status: 500,
        });
        turnSwitch("v3x.club", true);
      },
    ],
    [
      "tracker-composed",
      "Trackers — v3x.club, une ligne COMPOSÉE : tracker demandé, absent du moteur (demande T1), activé, rien en cours",
      () => oneTracker("v3x.club"),
    ],
    [
      "trackers-legend",
      "Trackers — la légende des codes de la liste : désactivé par vous, désactivé par une panne, sous le seuil, obligations rompues (POSÉS)",
      () => {
        poseTwoBrokenObligations();
        window.__mocks?.poseAlertThreshold("c411", 1.5);
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-list",
      "Torrents — une ligne par entrée, tous trackers",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-list-filtered",
      "Torrents — filtrés sur un tracker",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          trackersFilter: "c411",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-empty",
      "Torrents — rien en cours nulle part",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setDownloadsEmpty(true);
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-empty-filtered",
      "Torrents — rien en cours sur le tracker filtré",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setTrackerIdle("draupnirr.xyz");
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          trackersFilter: "draupnirr.xyz",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-one",
      "Torrents — une seule entrée dans le client (les autres retirées, POSÉ)",
      () => oneCard(SEEDING_ENTRY, {}),
    ],
    [
      "torrents-loading",
      "Torrents — les lectures en cours",
      () => {
        poseReads({ latencyMilliseconds: HELD_BACK });
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    [
      "torrents-error",
      "Torrents — les lectures en échec",
      () => {
        poseReads({ status: 500 });
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    ...DEADLINE_STATES.flatMap(([id, words, fields]): NamedState[] => [
      [
        `torrent-card-deadline-${id}`,
        `Torrents — une entrée INVENTÉE (Harbor Lights sur rivertrack) : ${words}`,
        () => inventedCard(fields),
      ],
      [
        `torrent-panel-deadline-${id}`,
        `Torrents — son panneau : la ligne « Échéance » dit ${words}`,
        () => {
          inventedCard(fields);
          openTorrentPanel(INVENTED_HASH, INVENTED_TRACKER);
        },
      ],
    ]),
    ...RATIO_RULES.map(([id, words, seedRule, requiredRatio]): NamedState => [
      `torrent-panel-ratio-${id}`,
      `Torrents — le panneau de l'entrée INVENTÉE, une obligation en cours : ${words}`,
      () => {
        inventedCard({ deadlineState: "dated", deadline: 1790860805 }, () => window.__mocks?.poseObligation({
          infoHash: INVENTED_HASH, sourceTracker: INVENTED_TRACKER, seedRule, minimumRatio: 1, requiredRatio,
          minimumSeedTimeSeconds: 72 * 3600, observedRatio: 0.6, accumulatedSeedTimeSeconds: 40 * 3600,
          hitAndRunCount: null,
        }));
        openTorrentPanel(INVENTED_HASH, INVENTED_TRACKER);
      },
    ]),
    ...RULE_CASES.map(([id, words, fields]): NamedState => [
      `torrent-panel-rule-${id}`,
      `Torrents — le panneau de l'entrée INVENTÉE, la règle appliquée : ${words}`,
      () => {
        // A row met since today's rule bound it reads « met » on its card, as the server serves it.
        const deadline = fields.satisfiedBy ? { deadlineState: "met" as const, deadline: null } : { deadlineState: "dated" as const, deadline: 1790860805 };
        inventedCard(deadline, () => window.__mocks?.poseObligation({
          infoHash: INVENTED_HASH, sourceTracker: INVENTED_TRACKER, hitAndRunCount: null, ...fields,
        }));
        openTorrentPanel(INVENTED_HASH, INVENTED_TRACKER);
      },
    ]),
    ...OBLIGATION_CASES.flatMap(([id, words, fields]): NamedState[] => {
      // MET AS THE SERVER JUDGES IT: its deadline is `met`, undated; else it is dated.
      const deadline = fields.satisfiedBy
        ? { deadlineState: "met" as const, deadline: null }
        : { deadlineState: "dated" as const, deadline: 1790860805 };
      const pose = () => window.__mocks?.poseObligation({
        infoHash: INVENTED_HASH, sourceTracker: INVENTED_TRACKER, hitAndRunCount: null, ...OBLIGATION_READ, ...fields,
      });
      return [
        [
          `torrent-card-judged-${id}`,
          `Torrents — la carte de l'entrée INVENTÉE, son obligation ${words}`,
          () => inventedCard(deadline, pose),
        ],
        [
          `torrent-panel-judged-${id}`,
          `Torrents — le panneau de l'entrée INVENTÉE, son obligation ${words}`,
          () => {
            inventedCard(deadline, pose);
            openTorrentPanel(INVENTED_HASH, INVENTED_TRACKER);
          },
        ],
      ];
    }),
    [
      "torrent-card-unwritten-rules",
      "Torrents — la carte de l'entrée INVENTÉE dont l'obligation n'a aucune règle écrite : « règles non renseignées », ni « en cours » ni échéance",
      () => inventedCard(UNWRITTEN_DEADLINE, () => window.__mocks?.poseObligation(UNWRITTEN_OBLIGATION)),
    ],
    [
      "torrent-panel-unwritten-rules",
      "Torrents — son panneau : « Obligation » et « Partage dû » disent « règles non renseignées », ni « 0 h » ni « en cours »",
      () => {
        inventedCard(UNWRITTEN_DEADLINE, () => window.__mocks?.poseObligation(UNWRITTEN_OBLIGATION));
        openTorrentPanel(INVENTED_HASH, INVENTED_TRACKER);
      },
    ],
    [
      "torrent-remove-confirm-unwritten-rules",
      "Torrents — « Retirer de qBittorrent » sur l'entrée INVENTÉE dont l'obligation n'a aucune règle écrite : la boîte dit que TorrentMate ne sait pas si le partage est dû",
      () => {
        inventedCard(UNWRITTEN_DEADLINE, () => window.__mocks?.poseObligation(UNWRITTEN_OBLIGATION));
        openRemoveConfirm(INVENTED_HASH, INVENTED_TRACKER);
      },
    ],
    [
      "torrent-card-long-name",
      "Torrents — un nom de 132 caractères, le plus long d'acquire.db, POSÉ sur President Curtis : entier, jamais coupé",
      () => oneCard(SEEDING_ENTRY, { name: LONG_NAME }),
    ],
    [
      "torrent-card-unlinked",
      "Torrents — une entrée sans média lié, POSÉE (le dossier réel Backrooms en attente d'arbitrage) : le dossier à la place de l'affiche",
      () => oneCard(SEEDING_ENTRY, UNLINKED),
    ],
    [
      "torrent-card-no-artwork",
      "Torrents — Lanterns, lié mais sans affiche : ses initiales mènent à sa fiche",
      () => oneCard(NO_ARTWORK_ENTRY, {}),
    ],
    [
      "torrent-card-no-popularity",
      "Torrents — le client ne dit pas les sources (chiffres COMPOSÉS, sources nulles) : « Sources inconnues », jamais 0",
      () =>
        oneCard(SEEDING_ENTRY, {
          ...FIGURES,
          swarmSeeds: null,
          swarmLeechers: null,
        }),
    ],
    [
      "torrent-card-downloading",
      "Torrents — Les Zinzins de l'Espace en téléchargement (réel, 34 %), débit inconnu",
      () => oneCard(DOWNLOADING_ENTRY, {}),
    ],
    [
      "torrent-card-stalled",
      "Torrents — une entrée bloquée, état POSÉ sur President Curtis",
      () => oneCard(SEEDING_ENTRY, { state: "stalled" }),
    ],
    [
      "torrents-replacement-withheld",
      "Torrents — la liste entière, une entrée INVENTÉE (Harbor Lights sur rivertrack) bloquée, son remplacement suspendu par le passage de reswitch : seule sa carte porte la puce « Remplacement suspendu »",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseEntry(SEEDING_ENTRY, { ...INVENTED, ...DEAD_DOWNLOAD() });
        applyState({ page: "trackers", trackersTab: "torrents", phase: "ready" });
      },
    ],
    [
      "torrent-card-replacement-withheld-long-name",
      "Torrents — la même entrée INVENTÉE sous un nom de 132 caractères : la puce et le nom entier tiennent à 390 px",
      () => inventedCard({ ...DEAD_DOWNLOAD(), name: LONG_INVENTED_NAME }),
    ],
    [
      "torrent-panel-replacement-withheld",
      "Torrents — le panneau de l'entrée INVENTÉE : depuis quand le remplacement est suspendu, puis la cause constatée et sa date",
      () => {
        inventedCard(DEAD_DOWNLOAD());
        openTorrentPanel(INVENTED_HASH, INVENTED_TRACKER);
      },
    ],
    [
      "torrent-card-paused",
      "Torrents — une entrée en pause, état POSÉ sur President Curtis",
      () => oneCard(SEEDING_ENTRY, { state: "paused" }),
    ],
    [
      "torrent-card-queued",
      "Torrents — une entrée en file d'attente, état POSÉ sur President Curtis",
      () => oneCard(SEEDING_ENTRY, { state: "queued" }),
    ],
    [
      "torrent-card-errored",
      "Torrents — une entrée en erreur et sa raison, POSÉES sur President Curtis",
      () =>
        oneCard(SEEDING_ENTRY, {
          state: "errored",
          errorCode: "local_error",
        }),
    ],
    [
      "torrent-card-missing",
      "Torrents — une entrée dont les fichiers sont introuvables, état POSÉ sur President Curtis",
      () => oneCard(SEEDING_ENTRY, { state: "missing" }),
    ],
    [
      "torrent-card-cross-seed",
      "Torrents — le cross-seed de President Curtis sur draupnirr.xyz, son point d'origine",
      () => oneCard(CROSS_SEED, {}),
    ],
    [
      "torrent-card-volumes",
      "Torrents — au repos : reçu et envoyé (chiffres du client COMPOSÉS sur President Curtis)",
      () => oneCard(SEEDING_ENTRY, FIGURES),
    ],
    [
      "torrent-card-downloading-progress",
      "Torrents — en téléchargement : la barre et le débit de réception (débit COMPOSÉ sur Les Zinzins de l'Espace)",
      () => oneCard(DOWNLOADING_ENTRY, DOWNLOADING),
    ],
    [
      "torrent-card-uploading-rate",
      "Torrents — en envoi : le débit d'envoi seul, sans barre (COMPOSÉ sur President Curtis)",
      () => oneCard(SEEDING_ENTRY, { ...FIGURES, uploadRate: UPLOAD_RATE }),
    ],
    [
      "torrent-card-film",
      "Torrents — l'entrée d'un film, POSÉE (On l'appelait Robin des Bois, nom de release composé) : l'affiche ouvre la fiche du film",
      () => oneCard(SEEDING_ENTRY, FILM),
    ],
    [
      "torrent-panel",
      "Torrents — le panneau d'une entrée liée, la saison 22 d'American Dad! (chiffres COMPOSÉS)",
      () => {
        oneCard(SEASON_ENTRY, {
          ...FIGURES,
          downloadedBytes: 9040170236,
          uploadedBytes: 11842622909,
        });
        openTorrentPanel(SEASON_ENTRY, "c411");
      },
    ],
    [
      "torrent-panel-episode",
      "Torrents — le panneau d'un épisode : le média nomme la série et S01E10 (chiffres COMPOSÉS)",
      () => {
        oneCard(SEEDING_ENTRY, FIGURES);
        openTorrentPanel(SEEDING_ENTRY, "c411");
      },
    ],
    [
      "torrent-card-no-tracker",
      "Torrents — une entrée sur aucun des trackers configurés (POSÉ) : aucun tracker nommé sur la carte",
      () => oneCard(SEEDING_ENTRY, { ...FIGURES, tracker: null }),
    ],
    [
      "torrent-panel-no-tracker",
      "Torrents — son panneau : pas de ligne « Tracker », « Retirer » toujours offert",
      () => {
        oneCard(SEEDING_ENTRY, { ...FIGURES, tracker: null });
        openTorrentPanel(SEEDING_ENTRY, "");
      },
    ],
    [
      "torrent-panel-unlinked",
      "Torrents — le panneau d'une entrée sans média, POSÉE : « Identifier » mène au dossier Backrooms",
      () => {
        oneCard(SEEDING_ENTRY, UNLINKED);
        openTorrentPanel(SEEDING_ENTRY, "c411");
      },
    ],
    [
      "torrent-panel-unlinked-no-folder",
      "Torrents — le panneau d'une entrée sans média ni dossier, POSÉE : « Aucun dossier à identifier. »",
      () => {
        oneCard(SEEDING_ENTRY, { ...UNLINKED, folder: null });
        openTorrentPanel(SEEDING_ENTRY, "c411");
      },
    ],
    [
      "torrent-panel-partial",
      "Torrents — le panneau quand le client ne dit rien de plus : chaque chiffre « inconnu »",
      () => {
        oneCard(SEEDING_ENTRY, {});
        openTorrentPanel(SEEDING_ENTRY, "c411");
      },
    ],
    [
      "torrent-swipe-remove",
      "Torrents — une carte glissée à gauche, son tiroir « Retirer » ouvert",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
        swipeFirstCardOpen();
      },
    ],
    [
      "torrents-obligation-done",
      "Torrents — une obligation terminée, POSÉE sur American Dad! (le back-end lira satisfied_at), le torrent toujours en seed",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setObligationSatisfied(
          "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb",
        );
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    [
      "torrent-remove-confirm",
      "Torrents — « Retirer de qBittorrent » sur un torrent qui ne doit plus rien, son obligation terminée POSÉE (le back-end lira satisfied_at)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setObligationSatisfied(
          "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb",
        );
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
        openRemoveConfirm("e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb", "c411");
      },
    ],
    [
      "torrent-remove-confirm-obligation",
      "Torrents — « Retirer de qBittorrent » sur un torrent qui doit une obligation",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
        openRemoveConfirm("66e23ab395c438b7db4f7c855bd451d8bb1f0046", "c411");
      },
    ],
    [
      "torrent-remove-confirm-shared",
      "Torrents — « Retirer de qBittorrent » sur une entrée dont un autre tracker partage les fichiers, sous obligation",
      () => {
        window.__mocks?.reset();
        dropReads();
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
        openRemoveConfirm("7c1e0b2f95c438b7db4f7c855bd451d8bb1f0046", "draupnirr.xyz");
      },
    ],
    [
      "torrents-client-unavailable",
      "Torrents — qBittorrent ne répond pas (clientAvailable faux, POSÉ)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setClientUnavailable(true);
        applyState({ page: "trackers", trackersTab: "torrents", phase: "ready" });
      },
    ],
    [
      "trackers-no-client",
      "Trackers — un bloc de la configuration pour un tracker sans client : il est listé, désactivé, et dit pourquoi (POSÉ sur lacale)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseNoClient("lacale");
        applyState({ page: "trackers", trackersTab: "trackers", phase: "ready" });
      },
    ],
    [
      "torrents-client-off",
      "Torrents — le client de torrents est désactivé ou non configuré (clientOff vrai, POSÉ)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setClientOff(true);
        applyState({ page: "trackers", trackersTab: "torrents", phase: "ready" });
      },
    ],
    [
      "torrent-removed-files-kept",
      "Torrents — retiré, fichiers conservés car dans la bibliothèque (O-14 A), la raison POSÉE",
      () => removeKeeping(["library"]),
    ],
    [
      "torrent-removed-files-kept-reasons",
      "Torrents — retiré, fichiers conservés pour deux raisons (bibliothèque, partagés), POSÉES",
      () => removeKeeping(["library", "shared"]),
    ],
    [
      "torrents-external-removal",
      "Torrents — une entrée retirée À LA MAIN dans qBittorrent, son obligation libérée, POSÉ sur Ted Lasso (le back-end lira la libération)",
      () => {
        // A DERIVATION, SHOWN AS ONE: no real obligation has been released, so
        // a removal by hand is posed on a real entry.
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseExternalRemoval(
          "e1af6819d9e3159e0aa191b534b6a66af4344788",
        );
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    [
      "torrent-panel-obligation-met-time",
      "Torrents — le panneau d'une obligation terminée par son temps de seed, POSÉE sur American Dad! : le message in-app « Obligation terminée » et ses 72 h",
      () => {
        oneCard(SEASON_ENTRY, {});
        window.__mocks?.setObligationSatisfied(SEASON_ENTRY);
        openTorrentPanel(SEASON_ENTRY, "c411");
      },
    ],
    [
      "torrent-panel-obligation-met-ratio",
      "Torrents — le panneau d'une obligation terminée par son ratio (1,10 = minimum + marge), POSÉE sur American Dad!",
      () => {
        oneCard(SEASON_ENTRY, {});
        window.__mocks?.poseObligationMetByRatio(SEASON_ENTRY);
        openTorrentPanel(SEASON_ENTRY, "c411");
      },
    ],
    [
      "torrent-panel-obligation-released-here",
      "Torrents — le panneau d'un torrent retiré depuis TorrentMate avant la fin de son obligation, POSÉ sur President Curtis : parti, « Obligation libérée »",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseRemovedHere(SEEDING_ENTRY, false);
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
        openTorrentPanel(SEEDING_ENTRY, "c411");
      },
    ],
    [
      "torrent-panel-obligation-released-after-met",
      "Torrents — le panneau d'un torrent retiré depuis TorrentMate, son obligation déjà terminée, POSÉ sur President Curtis",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseRemovedHere(SEEDING_ENTRY, true);
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
        openTorrentPanel(SEEDING_ENTRY, "c411");
      },
    ],
    [
      "torrent-panel-obligation-released-by-hand",
      "Torrents — le panneau d'un torrent retiré À LA MAIN dans qBittorrent, POSÉ sur Ted Lasso : parti, « Obligation libérée » hors de TorrentMate",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseExternalRemoval(EXTERNAL_ENTRY);
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
        openTorrentPanel(EXTERNAL_ENTRY, "c411");
      },
    ],
    [
      "tracker-alert-active",
      "Trackers — un tracker sous son propre seuil d'alerte, seuil POSÉ sur c411 (economy.alert_threshold : une demande, la clé manque au moteur)",
      () => {
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseAlertThreshold("c411", 1.5);
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "tracker-identifier-refused",
      "Trackers — un tracker qui refuse l'identifiant configuré, POSÉ sur draupnirr.xyz (le back-end lira le refus)",
      () => {
        // A DERIVATION, SHOWN AS ONE: no real tracker refuses its identifier.
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.poseIdentifierRefused("draupnirr.xyz");
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "torrent-obligation-breached",
      "Torrents — une obligation rompue, le torrent toujours actif, POSÉE sur Star Trek: Strange New Worlds (le back-end lira la rupture)",
      () => {
        // A DERIVATION, SHOWN AS ONE: no real obligation has been broken.
        window.__mocks?.reset();
        dropReads();
        window.__mocks?.setObligationBreached(
          "8d51568b1a4f46e1fb7e7b535b52a5203312fc28",
        );
        applyState({
          page: "trackers",
          trackersTab: "torrents",
          phase: "ready",
        });
      },
    ],
    [
      "tracker-broken-obligations",
      "Trackers — deux obligations rompues, leur torrent parti, POSÉES sur Lanterns et Ted Lasso (le back-end lira la rupture)",
      () => {
        // A DERIVATION, SHOWN AS ONE: no real obligation has been broken.
        poseTwoBrokenObligations();
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
      },
    ],
    [
      "tracker-broken-obligations-open",
      "Trackers — le panneau de c411 et ses obligations rompues, chacune avec « Vu »",
      () => {
        poseTwoBrokenObligations();
        applyState({
          page: "trackers",
          trackersTab: "trackers",
          phase: "ready",
        });
        // THE ROW OPENED THE WAY A FINGER OPENS IT, once drawn: its panel lists them.
        owed(() => {
          document
            .querySelector<HTMLElement>('#view [data-tracker-open="c411"]')
            ?.click();
        }, OPEN_AFTER);
      },
    ],
  ];
}
