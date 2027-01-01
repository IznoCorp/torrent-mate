// Row 880: an entry's deadline says what the server states (`deadlineState`), never « Aucune
// échéance » for a torrent that still owes seeding. Unknown is said unknown; only a closed
// obligation (met, broken, released) draws no deadline mark and no « Échéance » line, the
// obligation's own mark and line saying it with its date.
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { freezeClock } from "../../lib/clock";
import { factsOf } from "./panel-torrent";
import type { Download } from "./queries";
import { deadlineOf, torrentItemMarkup } from "./torrent-card";

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => true }),
}));

// READ BEFORE THE DEADLINES THE CASES NAME: one already passed reads « reached » (its own cases).
freezeClock("2026-09-20");

// AN INVENTED ENTRY: no real title, tracker nor figure.
const TRACKER = "rivertrack";
const [seeded] = DOWNLOADS as unknown as Download[];
const invented: Download = {
  ...seeded, name: "Harbor.Lights.S01E03.1080p.WEB", title: "Harbor Lights", tracker: TRACKER,
  ids: null, poster: null, crossSeed: null, deadline: null, rulesTracker: null,
};
const DEADLINE_LABEL = () => i18next.t("screens.torrents.panel.deadline");
const OBLIGATION_LABEL = () => i18next.t("screens.torrents.panel.obligation");

/**
 * The words the card's deadline mark draws, or null when it draws none.
 *
 * @param entry The entry.
 * @returns The mark's text, or null.
 */
function cardDeadline(entry: Download): string | null {
  const markup = torrentItemMarkup(entry, undefined, false, () => undefined);
  // The mark is one element: its opening tag carries the part, its text follows up to the next tag.
  const found = /data-part="torrents\/deadline"[^>]*>([^<]*)</.exec(markup);
  return found === null ? null : found[1].trim();
}

/**
 * The value of the panel's « Échéance » line, or null when it has none.
 *
 * @param entry The entry.
 * @returns The line's value, or null.
 */
function panelDeadline(entry: Download): string | null {
  return factsOf(entry, undefined).find((line) => line.c === DEADLINE_LABEL())?.v ?? null;
}

describe("an entry's deadline, as the server states it", () => {
  it.each([
    ["owedUndated", null, "Partage dû, échéance non enregistrée"], // french-ok: rendered output the card and panel draw
    ["rulesUnwritten", TRACKER, "Règles de partage de rivertrack non renseignées"], // french-ok: rendered output the card and panel draw
    ["rulesUnknown", null, "Règles de partage inconnues"], // french-ok: rendered output the card and panel draw
    ["seedTimeUnknown", null, "Échéance inconnue"], // french-ok: rendered output the card and panel draw
  ] as const)("%s is said on the card and the panel alike", (state, rulesTracker, words) => {
    const entry: Download = { ...invented, deadlineState: state, rulesTracker };

    expect(cardDeadline(entry)).toBe(words);
    expect(panelDeadline(entry)).toBe(words);
  });

  it("names the tracker whose rules are missing, the served one, not the entry's", () => {
    const entry: Download = { ...invented, deadlineState: "rulesUnwritten", rulesTracker: "quietshelf" };

    expect(cardDeadline(entry)).toBe("Règles de partage de quietshelf non renseignées"); // french-ok: rendered output the card and panel draw
  });

  it("dates a dated deadline, the day alone on the panel", () => {
    const entry: Download = { ...invented, deadlineState: "dated", deadline: 1790860805 };
    const day = deadlineOf(entry)?.date;

    expect(day).toBeTruthy();
    expect(cardDeadline(entry)).toBe(i18next.t("screens.torrents.deadline", { date: day }));
    expect(panelDeadline(entry)).toBe(day);
  });

  // THE SERVER CLOSES THE OBLIGATION AT ITS NEXT READING: until then a passed date is no date to wait for.
  it("says a dated deadline that has passed is reached and checked at the next reading, never its past date", () => {
    const entry: Download = { ...invented, deadlineState: "dated", deadline: Date.UTC(2026, 8, 19, 9) / 1000 };

    expect(cardDeadline(entry)).toBe("Échéance atteinte, vérification au prochain relevé"); // french-ok: the operator's words
    expect(panelDeadline(entry)).toBe("Atteinte, vérification au prochain relevé"); // french-ok: under the label « Échéance »
  });

  it("reads a « dated » state served with no day as unknown, never as a blank day", () => {
    const entry: Download = { ...invented, deadlineState: "dated", deadline: null };

    expect(cardDeadline(entry)).toBe("Échéance inconnue"); // french-ok: rendered output the card and panel draw
  });

  it.each(["met", "breached", "released"] as const)("%s draws no deadline mark and no « Échéance » line", (state) => {
    const entry: Download = { ...invented, deadlineState: state };

    expect(cardDeadline(entry)).toBeNull();
    expect(panelDeadline(entry)).toBeNull();
  });

  // THE PANEL'S TWO LINES NEVER CONTRADICT: with no obligation row bound, « Obligation » follows the
  // served state word for word with the card, never « aucune » beside a deadline saying seeding is owed.
  it.each([
    ["owedUndated", null, "non enregistrée"], // french-ok: rendered output the panel draws
    ["rulesUnwritten", TRACKER, "règles non renseignées"], // french-ok: rendered output the panel draws
    ["rulesUnknown", null, "inconnue"],
    ["seedTimeUnknown", null, "en cours"],
    ["dated", null, "en cours"],
    ["met", null, "terminée"], // french-ok: rendered output the panel draws
    ["breached", null, "rompue"],
    ["released", null, "libérée"], // french-ok: rendered output the panel draws
  ] as const)("%s: the « Obligation » line follows the card's state word for word", (state, rulesTracker, words) => {
    const deadline = state === "dated" ? 1790860805 : null;
    const entry: Download = { ...invented, deadlineState: state, rulesTracker, deadline };
    const obligation = factsOf(entry, undefined).find((line) => line.c === OBLIGATION_LABEL())?.v;

    expect(obligation).toBe(words);
  });

  it("never says « Aucune échéance » again: the key is gone", () => {
    expect(i18next.exists("screens.torrents.noDeadline")).toBe(false);
  });
});

describe("a deadline read off the client's seeding time", () => {
  it("is said as the earliest date: that time stands still while nobody asks for the file", async () => {
    await i18next.changeLanguage("fr");
    expect(i18next.t("screens.torrents.deadline", { date: "3 mars" })).toContain("au plus tôt");
    await i18next.changeLanguage("en");
    expect(i18next.t("screens.torrents.deadline", { date: "3 March" })).toContain("at the earliest");
    await i18next.changeLanguage("fr");
  });
});
