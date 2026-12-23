// Row 880: an entry's deadline says what the server states (`deadlineState`), never « Aucune
// échéance » for a torrent that still owes seeding. Unknown is said unknown; only a closed
// obligation (met, broken, released) draws no deadline mark and no « Échéance » line, the
// obligation's own mark and line saying it with its date.
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { factsOf } from "./panel-torrent";
import type { Download } from "./queries";
import { deadlineOf, torrentItemMarkup } from "./torrent-card";

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => true }),
}));

// AN INVENTED ENTRY: no real title, tracker nor figure.
const TRACKER = "rivertrack";
const [seeded] = DOWNLOADS as unknown as Download[];
const invented: Download = {
  ...seeded, name: "Harbor.Lights.S01E03.1080p.WEB", title: "Harbor Lights", tracker: TRACKER,
  ids: null, poster: null, crossSeed: null, deadline: null, rulesTracker: null,
};
const DEADLINE_LABEL = () => i18next.t("screens.torrents.panel.deadline");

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
    ["owedUndated", null, "Partage dû, échéance non enregistrée"],
    ["rulesUnwritten", TRACKER, "Règles de partage de rivertrack non renseignées"],
    ["rulesUnknown", null, "Règles de partage inconnues"],
    ["seedTimeUnknown", null, "Échéance inconnue"],
  ] as const)("%s is said on the card and the panel alike", (state, rulesTracker, words) => {
    const entry: Download = { ...invented, deadlineState: state, rulesTracker };

    expect(cardDeadline(entry)).toBe(words);
    expect(panelDeadline(entry)).toBe(words);
  });

  it("names the tracker whose rules are missing, the served one, not the entry's", () => {
    const entry: Download = { ...invented, deadlineState: "rulesUnwritten", rulesTracker: "quietshelf" };

    expect(cardDeadline(entry)).toBe("Règles de partage de quietshelf non renseignées");
  });

  it("dates a dated deadline, the day alone on the panel", () => {
    const entry: Download = { ...invented, deadlineState: "dated", deadline: 1790860805 };
    const day = deadlineOf(entry)?.date;

    expect(day).toBeTruthy();
    expect(cardDeadline(entry)).toBe(i18next.t("screens.torrents.deadline", { date: day }));
    expect(panelDeadline(entry)).toBe(day);
  });

  it("reads a « dated » state served with no day as unknown, never as a blank day", () => {
    const entry: Download = { ...invented, deadlineState: "dated", deadline: null };

    expect(cardDeadline(entry)).toBe("Échéance inconnue");
  });

  it.each(["met", "breached", "released"] as const)("%s draws no deadline mark and no « Échéance » line", (state) => {
    const entry: Download = { ...invented, deadlineState: state };

    expect(cardDeadline(entry)).toBeNull();
    expect(panelDeadline(entry)).toBeNull();
  });

  it("never says « Aucune échéance » again: the key is gone", () => {
    expect(i18next.exists("screens.torrents.noDeadline")).toBe(false);
  });
});
