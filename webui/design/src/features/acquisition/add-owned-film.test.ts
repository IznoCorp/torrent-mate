// A film the library already holds is REPLACED from the « + » screen, behind a confirmation that says what
// goes (DOIT-8): its folder, its quality, and that the copy in place stays until the new one is filed.
//
// WHAT MAKES THIS NON-VACUOUS. The act that stood here before raised a confirmation whose « Remplacer »
// marked the row added, toasted « la version en place sera remplacée » and sent NOTHING; it was withdrawn,
// and a held film then offered no act at all. Each leg below reads what leaves: the panel's act, the
// confirmation's own words, the request `askReplacement` receives, and what is said when it is refused. A
// confirmation that sends nothing, one that names no folder, and a panel that offers the act to an account
// that may not delete from the library all fail here.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { addVerb } from "./add-label";
import { beginVisit, setVisitMode } from "./add-visit";
import type { SearchResult, SearchResults } from "./types";

const held = vi.hoisted(() => ({
  results: [] as unknown[],
  client: null as unknown,
  answer: { replacing: true } as unknown,
  rights: null as string[] | null,
  sent: [] as { method: string; address: string; body: unknown }[],
  refusal: null as unknown,
  verbs: new Map<string, (value: string, element: HTMLElement) => void>(),
}));

vi.mock("./search-queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./search-queries")>()),
  searchResults: () => ({ total: held.results.length, shown: held.results.length, results: held.results } as SearchResults),
}));

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({
    holds: (right: string) => held.rights === null || held.rights.includes(right),
    holdsAny: (rights: readonly string[]) => held.rights === null || rights.some((right) => held.rights!.includes(right)),
  }),
}));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (method: string, address: string, body: unknown) => {
    held.sent.push({ method, address, body });
    if (held.refusal !== null) throw held.refusal;
    return held.answer;
  },
  get sharedQueryClient() {
    return held.client;
  },
}));

vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  store: { touch: () => {}, read: () => ({ state: {} }) },
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => void held.verbs.set(name, act),
  registeredVerbNames: () => [...held.verbs.keys()],
}));

import { fillDialogDoor, fillToastDoor } from "../../lib/shell-doors";
import { searchKey } from "./search-queries";
import "./panel-add";
import "./add-verbs";
import "./replace-film";

await i18next.changeLanguage("fr");

// THE RESULTS ARE THE CACHE'S, as on the screen: what an act writes there is what the panel then draws.
const client = new QueryClient();
const KEY = searchKey("dune", undefined);
held.client = client;
Object.defineProperty(held, "results", {
  get: () => client.getQueryData<{ pages: SearchResults[] }>(KEY)?.pages[0]?.results ?? [],
  set: (results: SearchResult[]) => void client.setQueryData(KEY, { pages: [{ total: results.length, results }], pageParams: [0] }),
});

const opened: DialogDescriptor[] = [];
const said: string[] = [];
fillDialogDoor({ open: (dialog: DialogDescriptor) => void opened.push(dialog), replace: () => false, close: () => {}, isOpen: () => false });
fillToastDoor({ show: ({ message }: { message: string }) => void said.push(message) } as never);

const COPY = {
  seedDuty: "none", seedOwedUntil: null, diskReadable: true, replacing: false,
  folders: ["films/Dune (2021)"], quality: "1080p",
};
const ownedFilm = {
  title: "Dune", kind: "movie", year: 2021, owned: true, followed: false, ids: { tmdb: 438631 }, poster: null, ownedCopy: COPY,
} as unknown as SearchResult;
const ownedShow = { title: "Silo", kind: "show", year: 2023, owned: true, ids: { tvdb: 403245 } } as unknown as SearchResult;

const NO_CACHE: PanelCache = { held: () => undefined };

type Act = { text: string; desactive?: boolean; target: Record<string, unknown> };

/** The acts a result's panel offers. */
function actsOf(position: number): Act[] {
  const descriptor = producerFor("add")?.(String(position), NO_CACHE);
  if (!descriptor) throw new Error("the result has no panel");
  const actions = (descriptor.blocs ?? []).flatMap((bloc) => (bloc && bloc.type === "actions" ? bloc.actions : []));
  return actions.flatMap((action) => (action ? [action as unknown as Act] : []));
}

/** Everything a confirmation says, as one text. */
function wordsOf(dialog: DialogDescriptor): string {
  return JSON.stringify([dialog.heading, dialog.body]);
}

/** Presses « Remplacer… » on a result's panel. */
const press = (position: number) => held.verbs.get("replace")!(String(position), {} as HTMLElement);

/** Lets the confirmed request and its answer settle. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("a film the library already holds, on the « + » screen", () => {
  beforeEach(() => {
    beginVisit();
    setVisitMode("follow");
    held.results = [ownedFilm, ownedShow];
    held.rights = null;
    held.sent.length = 0;
    held.refusal = null;
    opened.length = 0;
    said.length = 0;
  });

  it("offers « Remplacer… » and never « Ajouter »: the act asks a question first", () => {
    const acts = actsOf(0);

    expect(acts.some((act) => "add" in act.target)).toBe(false);
    expect(acts.find((act) => "replace" in act.target)).toMatchObject({ text: "Remplacer…", target: { replace: "0" } }); // french-ok: the interface's own output, asserted
    expect(acts.some((act) => "mediasheet" in act.target)).toBe(true);
  });

  it("offers nothing to an account that may not delete from the library", () => {
    held.rights = ["acquisition.request"];

    expect(actsOf(0).some((act) => "replace" in act.target)).toBe(false);
  });

  it("offers no request, of a film held nor of a show, once the account may ask for nothing", () => {
    // THE RESULT'S PANEL OUTLIVES ITS SCREEN: left open, it still offered « Suivre » to be refused.
    expect(actsOf(1).some((act) => "add" in act.target)).toBe(true);
    held.rights = ["library.read", "library.delete"];

    for (const position of [0, 1]) expect(actsOf(position).some((act) => "add" in act.target || "replace" in act.target)).toBe(false);
  });

  describe("to an account that chooses its own quality and may not delete from the library", () => {
    beforeEach(() => { held.rights = ["acquisition.request", "acquisition.quality.own"]; });

    it("offers each quality above the copy in place, and sends the one chosen", async () => {
      held.results = [{ ...ownedFilm, ids: { tmdb: 9004 }, ownedCopy: { ...COPY, quality: "720p" } }];
      expect(actsOf(0).some((act) => "replace" in act.target)).toBe(true);

      press(0);
      const acts = opened[0]!.actions;
      expect(acts.slice(0, -1).map((act) => act.text)).toEqual(
        ["1080p", "2160p"].map((quality) => i18next.t("verbs.replacement.askIn", { quality })));
      expect(wordsOf(opened[0]!)).toContain(i18next.t("verbs.replacement.onlyAbove"));
      acts[1]!.run!();
      await settled();

      expect(held.sent[0]!.body).toMatchObject({ providerId: 9004, resolution: "2160p" });
    });

    it.each(["2160p", null])("offers nothing over a copy in %s: none is above it, or nobody can tell", (quality) => {
      held.results = [{ ...ownedFilm, ownedCopy: { ...COPY, quality } }];

      expect(actsOf(0).some((act) => "replace" in act.target)).toBe(false);
      press(0);
      expect(opened).toEqual([]);
    });
  });

  it("says a replacement already asked, and offers it no second time", () => {
    held.results = [{ ...ownedFilm, ownedCopy: { ...COPY, replacing: true } }];

    expect(actsOf(0).find((act) => "replace" in act.target)).toMatchObject({ text: "Remplacement demandé", desactive: true }); // french-ok: the interface's own output, asserted
  });

  it("confirms first, naming the folder and the quality, and that the copy stays until the new one is filed", () => {
    press(0);

    expect(held.sent).toEqual([]);
    expect(opened).toHaveLength(1);
    const words = wordsOf(opened[0]!);
    expect(words).toContain("Dune");
    expect(words).toContain("films/Dune (2021)");
    expect(words).toContain("1080p");
    expect(words).toContain(i18next.t("verbs.replacement.staysUntilFiled"));
    const [confirm, cancel] = opened[0]!.actions;
    expect(cancel!.dismiss).toBe(true);
    expect(confirm!.run).toBeTypeOf("function");
  });

  it("says a quality that was never read as unread, never as a quality", () => {
    held.results = [{ ...ownedFilm, ownedCopy: { ...COPY, quality: null } }];

    press(0);

    expect(wordsOf(opened[0]!)).toContain(i18next.t("verbs.replacement.qualityUnread"));
  });

  it("says that only a version ranked above the copy in place is taken", () => {
    press(0);

    const words = wordsOf(opened[0]!);
    expect(words).toContain(i18next.t("verbs.replacement.onlyBetter"));
    expect(words).not.toContain(i18next.t("verbs.replacement.uncompared.text"));
  });

  it("says that the new version is compared with nothing when the copy's quality is not known", () => {
    // NO SILENT REPLACEMENT: the server sets no floor on a copy it could not describe, so the person confirms
    // knowing the new version may be lower than, or the same as, the one in place.
    held.results = [{ ...ownedFilm, ownedCopy: { ...COPY, quality: null } }];

    press(0);

    const words = wordsOf(opened[0]!);
    expect(words).toContain(i18next.t("verbs.replacement.uncompared.heading"));
    expect(words).toContain(i18next.t("verbs.replacement.uncompared.text"));
    expect(words).not.toContain(i18next.t("verbs.replacement.onlyBetter"));
  });

  it.each([
    ["waits", "verbs.replacement.seed.waits"],
    ["unknown", "verbs.replacement.seed.unknown"],
    [null, "verbs.replacement.seed.unreadable"],
  ])("says that the filing will wait when the held copy's seeding is %s", (seedDuty, key) => {
    held.results = [{ ...ownedFilm, ownedCopy: { ...COPY, seedDuty } }];

    press(0);

    expect(wordsOf(opened[0]!)).toContain(i18next.t(key));
  });

  it("sends the replacement once confirmed, by the film's identity, and says it is asked", async () => {
    press(0);
    opened[0]!.actions[0]!.run!();
    await settled();

    expect(held.sent).toEqual([{
      method: "POST",
      address: "/api/v1/acquisition/replacements",
      // NO YEAR: the result says the library's, and the server reads the provider's, which tells the releases apart.
      body: { title: "Dune", kind: "movie", provider: "tmdb", providerId: 438631 },
    }]);
    expect(said).toEqual([i18next.t("verbs.replacement.asked", { title: "Dune" })]);
    expect(actsOf(0).find((act) => "replace" in act.target)).toMatchObject({ desactive: true });
    // WRITTEN WHERE IT STANDS, and the search not asked again: the list would move under the finger.
    expect(held.results.map((one) => (one as SearchResult).title)).toEqual(["Dune", "Silo"]);
    expect(client.getQueryState(KEY)?.isInvalidated).toBe(false);
  });

  it("keeps no memory of what was asked: what the server says of the copy is what the act says", async () => {
    press(0);
    opened[0]!.actions[0]!.run!();
    await settled();

    held.results = [ownedFilm]; // given up since, and read again

    expect(actsOf(0).find((act) => "replace" in act.target)).toMatchObject({ text: "Remplacer…", desactive: false }); // french-ok: the interface's own output, asserted
  });

  it("says the server's reason when the replacement is refused, and leaves the act offered", async () => {
    held.results = [{ ...ownedFilm, title: "Heat", ids: { tmdb: 949 } }];
    held.refusal = { status: 409, code: "replacement.already_asked" };
    press(0);
    opened[0]!.actions[0]!.run!();
    await settled();

    expect(said).toEqual([i18next.t("refusals.replacement.already_asked")]);
    expect(actsOf(0).find((act) => "replace" in act.target)).toMatchObject({ text: "Remplacer…" }); // french-ok: the interface's own output, asserted
  });

  it("still follows a show it holds, with no ellipsis promising a question", () => {
    expect(actsOf(1).some((act) => "add" in act.target)).toBe(true);
    expect(addVerb(ownedShow)).toBe("Suivre"); // french-ok: the engine's own output, asserted
  });

  it("still associates a held film in the identify mode", () => {
    setVisitMode("identify");
    expect(actsOf(0).some((act) => "add" in act.target)).toBe(true);
    expect(actsOf(0).some((act) => "replace" in act.target)).toBe(false);
  });
});
