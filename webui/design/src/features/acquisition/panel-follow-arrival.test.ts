// Dev audit 2 (E5): the panel of an arrival whose folder is not identified.
//
// 1. It promised « le catalogue n'a pas encore été récupéré » — a read that cannot happen while
//    the folder has no identity. An identified series with no season data still says it.
// 2. Left open while « Relancer l'étape » closed its journey, it stayed on its old pill and acts,
//    though the card said « clos »: nothing redrew it, an unidentified folder never getting the
//    identity the one existing wait is for.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";
import type { PanelCache } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";

const held = vi.hoisted(() => ({
  facts: null as unknown,
  client: undefined as unknown,
  shown: undefined as unknown,
  redraw: undefined as unknown as () => void,
}));

vi.mock("./follow-facts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./follow-facts")>()),
  followFacts: () => held.facts,
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  get sharedQueryClient() {
    return held.client;
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  panel: { isOpen: () => true, redraw: () => held.redraw() },
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: { panelDescriptor: held.shown, scen: "" } }) },
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-follow");
const { queueKey } = await import("../../lib/queue");
const cardModule = await import("./card-markup");

const SUBJECT = "Env100.Proof.S04.MULTi.VFF.1080p.WEB.x264-FW";

/** The facts of an arrival nobody identified: no sheet, no season data, its journey open. */
function unidentified(closure: string | null = null): FollowFacts {
  return {
    follow: { title: SUBJECT, kind: "show", status: "pending", year: "", ids: null, poster: null } as never,
    seasons: [],
    seasonsPending: false, catalogue: null,
    isFilm: false,
    kindKnown: false,
    incomplete: false,
    isFollowed: false,
    inLibrary: false,
    stage: "identification",
    toTake: false,
    toResolve: false,
    plexMatch: false,
    tunnelError: false,
    failures: [],
    closure,
    setAside: false,
    hasSheet: false,
  } as unknown as FollowFacts;
}

const cache: PanelCache = { held: () => undefined };

/** Every word the panel draws, as one string. */
function words(): string {
  const descriptor = producerFor("media")?.(SUBJECT, cache);
  if (!descriptor) throw new Error("the follow panel has no descriptor");
  return JSON.stringify(descriptor);
}

beforeEach(async () => {
  held.client = new QueryClient();
  held.shown = { address: "media:" + SUBJECT };
  held.redraw = vi.fn();
  await i18next.changeLanguage("fr");
});

describe("the panel of a folder nobody identified", () => {
  it("promises no catalogue to read", () => {
    held.facts = unidentified();
    expect(words()).not.toContain(i18next.t("panels.follow.noSeasonData"));
  });

  it("still says it of an identified series with no season data", () => {
    held.facts = { ...unidentified(), hasSheet: true, follow: { ...(unidentified().follow), ids: { tvdb: 1 } } };
    expect(words()).toContain(i18next.t("panels.follow.noSeasonData"));
  });
});

describe("the panel of a library series the facts hold no sheet for", () => {
  it("says it has no season data: the medium is identified by the library", () => {
    held.facts = { ...unidentified(), kindKnown: true, inLibrary: true, hasSheet: false };
    expect(words()).toContain(i18next.t("panels.follow.noSeasonData"));
  });

  it("says it of a followed series too", () => {
    held.facts = { ...unidentified(), kindKnown: true, isFollowed: true, hasSheet: false };
    expect(words()).toContain(i18next.t("panels.follow.noSeasonData"));
  });
});

describe("the panel left open while its journey closes", () => {
  it("is drawn again once the queue holds the closure", () => {
    held.facts = unidentified();
    words();
    expect(held.redraw).not.toHaveBeenCalled();

    // « Relancer l'étape » closes the journey: the queue answers with the closed card.
    held.facts = unidentified(SUBJECT);
    (held.client as QueryClient).setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [], takeable: [] });

    expect(held.redraw).toHaveBeenCalledTimes(1);
  });

  it("is not drawn again while the journey stays open", () => {
    held.facts = unidentified();
    words();
    (held.client as QueryClient).setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [], takeable: [] });
    expect(held.redraw).not.toHaveBeenCalled();
  });
});

describe("the head of the panel of a folder nobody identified (dev pass 2026-12-22, N3)", () => {
  /** The descriptor the panel draws. */
  function drawn() {
    const descriptor = producerFor("media")?.(SUBJECT, cache);
    if (!descriptor) throw new Error("the follow panel has no descriptor");
    return descriptor;
  }

  it("wears the folder its card wears, and prints no episode count it does not have", () => {
    held.facts = unidentified();
    const { poster, meta } = drawn();
    expect(poster?.folder).toBe(i18next.t("surfaces.card.folder"));
    expect(JSON.stringify(meta)).not.toContain("—");
    expect(JSON.stringify(meta)).not.toContain(i18next.t("panels.follow.episodesSuffix").trim());
  });

  it("keeps the picture of an identified series, with its count", () => {
    held.facts = { ...unidentified(), kindKnown: true, hasSheet: true, fraction: "6/8" };
    const { poster, meta } = drawn();
    expect(poster?.folder).toBeUndefined();
    expect(JSON.stringify(meta)).toContain("6/8");
  });
});

describe("the head of the panel and the card of the same medium agree on the folder (N3)", () => {
  const { mediumCardMarkup } = cardModule;
  const WITH_IDS = { tvdb: 350665 };

  // The card's own rule is « no provider ids → folder tile » (`data-nonmedia="dossier"`); the
  // panel reads the same fact as `hasSheet`. Each case is a medium as a list could hold it.
  const CASES: [string, Partial<FollowFacts>, Record<string, number> | null][] = [
    ["an arrival nobody identified", {}, null],
    ["a followed medium with no provider id", { isFollowed: true }, null],
    ["a library series with no provider id", { inLibrary: true, kindKnown: true }, null],
    ["an identified series", { hasSheet: true, kindKnown: true }, WITH_IDS],
    ["a followed, identified series", { hasSheet: true, isFollowed: true, kindKnown: true }, WITH_IDS],
    ["a library, identified series", { hasSheet: true, inLibrary: true, kindKnown: true }, WITH_IDS],
  ];

  it.each(CASES)("%s", (_name, facts, ids) => {
    held.facts = { ...unidentified(), ...facts };
    const panelWearsFolder = producerFor("media")?.(SUBJECT, cache)?.poster?.folder !== undefined;
    const cardWearsFolder = mediumCardMarkup({
      title: SUBJECT,
      kind: "show",
      ids,
      poster: null,
      withoutPoster: true,
    } as never).includes('data-nonmedia="dossier"');

    expect(panelWearsFolder).toBe(cardWearsFolder);
    expect(panelWearsFolder).toBe(ids === null);
  });
});
