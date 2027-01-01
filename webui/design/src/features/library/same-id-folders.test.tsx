// An identifier several folders hold: what tells them apart is drawn, and nothing goes without the confirmation.
//
// WHAT MAKES THIS NON-VACUOUS. The delete dialog refused such an identifier and no screen settled it. Here the page's
// own markup is read, its two verbs are tapped through the registry, and the requests that leave are what is asserted.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { Action } from "../../ui/panel/contract";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { SameIdFolder, SameIdMedium } from "./same-id-acts";
import { forgetGestures } from "../../lib/one-gesture";

const opened: DialogDescriptor[] = [];
const toasts: string[] = [];
const shown: string[] = [];
const sent: { address: string; body: Record<string, unknown> }[] = [];
/** What the write answers, or throws when it is an error. */
let answer: unknown;
const verbs = new Map<string, (value: string, element: HTMLElement) => unknown>();

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  isRequestFailure: () => false,
  quietWhenCancelled: () => undefined,
  read: async () => [],
  send: async (_method: string, address: string, body: Record<string, unknown>) => {
    sent.push({ address, body });
    if (answer instanceof Error) throw answer;
    return answer;
  },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => unknown) => verbs.set(name, act),
}));
vi.mock("../../lib/unsent-words", () => ({
  neverHeldWords: (_failure: unknown, key: string) => i18next.t(key),
  deletionFailureWords: (_failure: unknown, key: string) => i18next.t(key),
}));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined,
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => toasts.push(message), hide: () => undefined },
  screens: { resolution: (folder: string) => shown.push(folder) },
}));

/** The rights of the account signed in. */
let held: string[] = [];
vi.mock("../../lib/account", () => ({ heldRights: () => ({ holds: (right: string) => held.includes(right) }), useRights: () => ({ holds: (right: string) => held.includes(right) }) }));

await import("./panel-folders");
const { producerFor } = await import("../../ui/panel/contract");
const { SameIdFolders } = await import("./same-id-folders");
const { installSameIdVerbs, sameIdKey, sameIdQuery } = await import("./same-id-acts");

/** One folder holding these episodes. */
function folder(name: string, episodes: string[], over: Partial<SameIdFolder> = {}): SameIdFolder {
  return {
    id: `Disk1:${name}`, disk: "Disk1", folder: name, videos: episodes.length, sizeBytes: 1024 ** 3, resolutions: ["1080p"],
    codecs: ["hevc"], audioLanguages: ["fr"], audioUnnamed: false, subtitleLanguages: [], episodes, otherFiles: 0, block: null, kept: null,
    owedUntil: null, tracker: null, ...over,
  };
}

/** A show in these folders. */
function show(...folders: SameIdFolder[]): SameIdMedium {
  return { ref: { provider: "tvdb", providerId: "1" }, kind: "show", title: "Demo", emptyEntries: 0, folders, seen: "state-1" };
}

const FIRST = folder("tv/Demo", ["S01E01", "S01E02"]);
const SECOND = folder("tv/Demo Uncut", ["S01E01", "S01E03"]);
let client: QueryClient;

/** The section's markup over these media. */
function drawn(...media: SameIdMedium[]): string {
  client.setQueryData(sameIdQuery.queryKey, media);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SameIdFolders)));
}

/** The panel a folder's row opens. */
function panelOf(medium: SameIdMedium, one: SameIdFolder) {
  client.setQueryData(sameIdQuery.queryKey, [medium]);
  return producerFor("same-id")!(`${sameIdKey(medium)}/${one.id}`, { held: (key) => client.getQueryData(key) });
}

/** The answers the panels of a medium's folders offer, disabled or not. */
const answersOf = (medium: SameIdMedium) => medium.folders.flatMap((one) =>
  (panelOf(medium, one)?.blocs ?? []).flatMap((block) => (block?.type === "actions" ? (block.actions as Action[]) : [])));
const named = (act: Action) => Object.keys(act.target ?? {})[0].replace("same-id-", "");
const offers = (medium: SameIdMedium) => answersOf(medium).filter((act) => !act.desactive).map(named);
const refused = (medium: SameIdMedium) => answersOf(medium).filter((act) => act.desactive).map(named);

/** Taps one verb on one folder. */
async function tap(verb: string, medium: SameIdMedium, on: SameIdFolder): Promise<void> {
  const control = { dataset: { sameIdMedium: sameIdKey(medium) } } as unknown as HTMLElement;
  await verbs.get(verb)?.(on.id, control);
}

/** Every sentence of the last dialog. */
function said(): string {
  return JSON.stringify(opened.at(-1)?.body);
}

beforeEach(() => {
  for (const list of [opened, toasts, shown, sent]) list.length = 0;
  held = ["library.delete", "pipeline.control", "acquisition.see.others"];
  answer = { ref: { provider: "tvdb", providerId: "1" }, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersDeleted: 1, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [] };
  client = new QueryClient();
  installSameIdVerbs(client);
});

describe("an identifier several folders hold", () => {
  it("draws nothing when there is none, and each folder with the episodes only it holds", () => {
    expect(drawn()).toBe("");
    const html = drawn(show(FIRST, SECOND));
    const only = (episodes: string) => i18next.t("screens.library.sameId.onlyHere", { episodes });
    expect(html).toContain(only("S01E02"));
    expect(html).toContain(only("S01E03"));
    // NO ACT ON A ROW (the operator, 2027-01-01): each opens its folder's panel, which its two answers lead.
    expect(html).not.toMatch(/data-same-id-(keep|another)/);
    expect(html.match(/<button[^>]*data-panel="same-id:show:tvdb:1\/Disk1:tv\/Demo/g)).toHaveLength(2);
    expect(offers(show(FIRST, SECOND))).toEqual(["keep", "another", "keep", "another"]);
    expect(JSON.stringify(panelOf(show(FIRST, SECOND), FIRST))).toContain(only("S01E02"));
  });

  it("says an audio track that names no language, beside those named or alone", () => {
    const line = (languages: string) => i18next.t("screens.library.sameId.audio", { languages });
    const unnamed = i18next.t("screens.library.sameId.audioUnnamed");
    const html = drawn(show({ ...FIRST, audioUnnamed: true }, { ...SECOND, audioLanguages: [], audioUnnamed: true }));
    expect(html).toContain(line(`FR, ${unnamed}`));
    expect(html).toContain(line(unnamed));
  });

  it("offers no « keep » that would delete a folder still owed, nor any over a folder it cannot read", () => {
    const owed = folder("tv/Demo Uncut", ["S01E01"], { kept: "seed_owed" });
    expect(refused(show(FIRST, owed))).toHaveLength(1);
    const unread = folder("tv/Demo Uncut", [], { block: "disk_unreachable" });
    // Both « keep », and the unreadable folder's « another medium ».
    expect(refused(show(FIRST, unread))).toHaveLength(3);
  });

  it("offers no « keep » on a folder that names another medium, nor any that would take it", () => {
    const corrected = folder("tv/Demo Uncut", ["S01E01"], { kept: "another_medium" });
    expect(refused(show(FIRST, corrected))).toHaveLength(2);
    // A third, true copy can go: the corrected one stays whatever is kept.
    expect(refused(show(FIRST, corrected, folder("tv/Demo Copy", ["S01E01"])))).toHaveLength(1);
  });

  it("names the folder the act left because it is another medium", async () => {
    const medium = show(FIRST, SECOND, folder("tv/Demo Copy", ["S01E01"]));
    drawn(medium);
    answer = { ref: medium.ref, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersDeleted: 1, foldersPartlyDeleted: 0, foldersOfAnotherMedium: ["tv/Demo Uncut"] };
    await tap("same-id-keep", medium, FIRST);
    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(opened).toHaveLength(2));
    expect(said()).toContain("tv/Demo Uncut");
  });

  it("asks before anything goes, naming what goes and what the kept folder lacks", async () => {
    const medium = show(FIRST, SECOND);
    drawn(medium);
    await tap("same-id-keep", medium, FIRST);
    expect(sent).toHaveLength(0);
    expect(said()).toContain("tv/Demo Uncut");
    expect(said()).toContain("S01E03");
    expect(said()).not.toContain("S01E02");

    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(toasts.at(-1)).toBe(i18next.t("screens.library.sameId.deleted", { title: "Demo" })));
    expect(sent).toEqual([{
      address: "/api/v1/library/duplicates/keep",
      body: { ref: medium.ref, kind: "show", seen: "state-1", keep: "Disk1:tv/Demo" },
    }]);
  });

  it("holds every answer of the section while one is out, and gives them back when it lands", async () => {
    const medium = show(FIRST, SECOND);
    drawn(medium);
    let land: (value: unknown) => void = () => undefined;
    const landed = answer;
    answer = new Promise((resolve) => { land = resolve; });
    await tap("same-id-keep", medium, FIRST);
    opened[0].actions[0].run?.();
    expect(refused(medium)).toHaveLength(4);
    land(landed);
    await vi.waitFor(() => expect(refused(medium)).toEqual([]));
    expect(sent).toHaveLength(1);
  });

  it("says before anything goes which copies do not name the language of an audio track, the kept one too", async () => {
    const warned = (folders: string) => i18next.t("screens.library.sameId.confirm.audioUnnamed", { folders });
    const unnamed = { ...SECOND, audioUnnamed: true };
    const going = show(FIRST, unnamed);
    drawn(going);
    await tap("same-id-keep", going, FIRST);
    expect(said()).toContain(warned("tv/Demo Uncut"));
    await tap("same-id-keep", going, unnamed);
    expect(said()).toContain(warned("tv/Demo Uncut"));
    const named = show(FIRST, SECOND);
    drawn(named);
    await tap("same-id-keep", named, FIRST);
    expect(said()).not.toContain(i18next.t("screens.library.sameId.confirm.audioUnnamedStrong"));
  });

  it("says why every folder was kept, never that one went", async () => {
    const medium = show(FIRST, SECOND);
    drawn(medium);
    answer = { ref: medium.ref, outcome: "kept", reason: "seed_owed", owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 0, foldersOfAnotherMedium: [] };
    await tap("same-id-keep", medium, FIRST);
    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(opened).toHaveLength(2));
    expect(said()).toContain(i18next.t("verbs.library.delete.keptSeedOwedUndated"));
    expect(toasts).not.toContain(i18next.t("screens.library.sameId.deleted", { title: "Demo" }));
  });

  it.each([
    { gone: 0, partly: 0, words: "keptAll" },
    { gone: 0, partly: 1, words: "keptPartly" },
    { gone: 1, partly: 0, words: "keptPartly" },
  ])("says « $words » of $gone folders gone and $partly partly gone", async ({ gone, partly, words }) => {
    const medium = show(FIRST, SECOND);
    drawn(medium);
    answer = {
      ref: medium.ref, outcome: "kept", reason: "failed", owedUntil: null, tracker: null,
      foldersDeleted: gone, foldersPartlyDeleted: partly, foldersOfAnotherMedium: [],
    };
    await tap("same-id-keep", medium, FIRST);
    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(opened).toHaveLength(2));
    expect(said()).toContain(i18next.t(`screens.library.sameId.${words}`));
  });

  it.each(["pipeline.control", "acquisition.see.others"])("offers no « another medium » without %s", (missing) => {
    held = held.filter((right) => right !== missing);
    expect(offers(show(FIRST, SECOND))).toEqual(["keep", "keep"]);
  });

  it("sends the other medium to identification and opens its screen; a refusal opens nothing and says so", async () => {
    const medium = show(FIRST, SECOND);
    drawn(medium);
    answer = { decisionId: "7", folder: "/disk/tv/Demo Uncut", candidatesCount: 2 };
    await tap("same-id-another", medium, SECOND);
    expect(sent.map((one) => [one.address, one.body.folder])).toEqual([["/api/v1/library/duplicates/reidentify", SECOND.id]]);
    expect(shown).toEqual(["/disk/tv/Demo Uncut"]);

    // A MOMENT LATER: a tap just after the answer belongs to the gesture before it.
    forgetGestures();
    answer = new Error("refused");
    await tap("same-id-another", medium, SECOND);
    expect(shown).toHaveLength(1);
    expect(toasts.at(-1)).toBe(i18next.t("screens.library.sameId.identifyRefused"));
    expect(opened).toHaveLength(0);
  });
});
