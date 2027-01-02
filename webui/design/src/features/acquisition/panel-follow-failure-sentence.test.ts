// The folder panel a card's body opens says each failed step's whole sentence above its acts (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. The producer is run as the panel opens, over facts naming a failure and over the same
// facts naming none. Mutants and the case that falls on each:
//   M1 the producer draws no note for `facts.failures`          → « says the whole sentence, first, above the acts ».
//   M2 the note is drawn although the facts name no failure     → « says no failure where the facts name none ».
//   M3 only the first sentence is drawn                         → « says one note for each sentence, in order ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import i18next from "i18next";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";
import "./panel-follow";

const facts = vi.hoisted(() => ({ value: null as unknown }));

vi.mock("./follow-facts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./follow-facts")>()),
  followFacts: () => facts.value,
}));

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()), store: { read: () => ({ state: { scen: "" } }) },
}));

/** The facts of a staged folder stopped on a dispatch, with the sentence its card's failure says (or none). */
function stopped(...failures: string[]): FollowFacts {
  return {
    follow: { title: "An Invented Film", kind: "movie", status: "pending", year: 2026, requesters: undefined, ids: null, poster: null } as never,
    seasons: [], seasonsPending: false, catalogue: null, isFilm: true, statusKnown: true, incomplete: false, isFollowed: false, inLibrary: false,
    stage: null, toTake: false, toResolve: false, plexMatch: false, tunnelError: true, failures, closure: null,
    setAside: false, hasSheet: false, journeyId: "tunnel-9", closureJourneyId: null, followKey: null, takeAcquisitionId: null,
  } as unknown as FollowFacts;
}

/** The folder panel's descriptor, as it opens over the facts. */
function panelOf(): { puce?: [string, string] | null; blocs?: ({ type: string; text?: string } | null)[] } {
  return producerFor("media")?.("dossier:media-9", { held: () => undefined } as unknown as PanelCache) as never;
}

/** The blocks of the folder panel, as it opens over the facts. */
function blocks(): { type: string; text?: string }[] {
  return (panelOf().blocs ?? []).filter((block): block is { type: string; text?: string } => block !== null);
}

beforeEach(async () => {
  facts.value = null;
  await i18next.changeLanguage("fr");
});

describe("the folder panel of a card stopped on a failed step", () => {
  it("says the whole sentence, first, above the acts", () => {
    const sentence = i18next.t("reasons.identityCause.old_style_nfo");
    facts.value = stopped(sentence);
    const shown = blocks();
    expect(shown[0]).toEqual({ type: "note", text: sentence });
    expect(shown.slice(1).some((block) => block.type === "actions")).toBe(true);
  });

  it("says one note for each sentence, in order, above the acts", () => {
    const first = i18next.t("reasons.identityCause.old_style_nfo");
    const second = i18next.t("reasons.identityCause.staged_no_id");
    facts.value = stopped(first, second);
    const shown = blocks();
    expect(shown.slice(0, 2)).toEqual([{ type: "note", text: first }, { type: "note", text: second }]);
    expect(shown.findIndex((block) => block.type === "actions")).toBeGreaterThan(1);
  });

  it("says no failure where the facts name none", () => {
    facts.value = stopped();
    expect(blocks().some((block) => block.type === "note" && (block.text ?? "").includes("{{"))).toBe(false);
    expect(blocks().filter((block) => block.type === "note")).toHaveLength(0);
  });
});

// The panel the media sheet's « Voir pourquoi elle n'est pas rangée » opens owes the reason (preprod reading of
// 2026-12-26). M4: no note for `facts.triageWait` → the first leg; M5: the chip keeps an acquisition's tone → the second.
describe.each(["kept_for_seeding", "not_own"])("the panel of a download the triage leaves alone (%s)", (reason) => {
  const left = (): FollowFacts => ({
    ...stopped(), tunnelError: false, triageWait: reason, stage: i18next.t(`surfaces.ladder.causeShort.${reason}`),
    follow: { title: "An Invented Film", kind: "movie", status: "acquiring", year: 2026, ids: null, poster: null } as never,
  });

  it("says the card's own reason, first", () => {
    facts.value = left();
    expect(blocks()[0]).toEqual({ type: "note", text: i18next.t(`surfaces.ladder.reasons.${reason}`) });
  });

  it("wears the neutral tone and the reason's short words, never an acquisition under way", () => {
    facts.value = left();
    const chip = panelOf().puce;
    facts.value = { ...left(), triageWait: null };
    const running = panelOf().puce;
    expect(chip?.[1]).toBe(i18next.t(`surfaces.ladder.causeShort.${reason}`));
    expect(chip?.[0]).not.toBe(running?.[0]);
    expect(chip?.[0]).toBe("neutral");
  });
});

// Filed, the panel still promised that the copy in place would stay « until the new one is filed » (lot DD).
describe("the panel of a film asked again", () => {
  const replaced = (shelved: string): FollowFacts => ({
    ...stopped(), tunnelError: false, drawn: { list: "now", card: { title: "An Invented Film", ladder: [
      { rung: "shelved", state: shelved, at: null }, { rung: "verified", state: "waiting", at: null }] } },
    follow: { title: "An Invented Film", kind: "movie", status: "acquiring", year: 2026, ids: null, poster: null, replacing: true } as never,
  } as unknown as FollowFacts);
  const notes = () => blocks().flatMap((block) => (block.type === "note" ? [block.text] : []));

  it("says the copy in place stays until the filing, and is gone from then on", () => {
    facts.value = replaced("now");
    expect(notes()).toContain(i18next.t("panels.follow.replacing"));
    facts.value = replaced("done");
    expect(notes()).toContain(i18next.t("panels.journey.replaced"));
    expect(notes()).not.toContain(i18next.t("panels.follow.replacing"));
  });
});
