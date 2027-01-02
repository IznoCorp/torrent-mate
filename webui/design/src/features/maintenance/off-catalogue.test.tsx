// The episodes the catalogue does not know: the facts are drawn, « it is right » asks before it answers for many, and
// everything is sent as it was shown.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import contract from "../../../../../contract/openapi.json";
import { dayOf } from "../../lib/clock";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { Message } from "../../ui/toast";
import type { CorrectionPreview, EpisodeCorrection, OffCatalogueFile, OffCatalogueShow, UnplacedShow } from "./off-catalogue-acts";
import { forgetGestures } from "../../lib/one-gesture";

const opened: DialogDescriptor[] = [];
const toasts: Message[] = [];
const sent: { address: string; body: unknown }[] = [];
/** What the write answers, or throws when it is an error. */
let answer: unknown;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  sharedQueryClient: undefined,
  read: async () => ({ shows: [], accepted: [], compared: 1, uncompared: 0, corrections: [] }),
  send: async (_method: string, address: string, body: unknown) => {
    sent.push({ address, body });
    if (answer instanceof Error) throw answer;
    return answer;
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: (message: Message) => toasts.push(message), hide: () => undefined, read: () => undefined },
}));

/** A text as the markup writes it. */
const written = (text: string) => text.replaceAll("'", "&#x27;");

const { accept, correct, dismiss, offCatalogueQuery, takeBack, undo } = await import("./off-catalogue-acts");
const { OffCatalogue } = await import("./off-catalogue");
const { CorrectionForm, isReading, listsNoSeason, PreviewLines, targetOf } = await import("./off-catalogue-form");
const { refusalWords } = await import("../../lib/refusal");

const say = (key: string, options?: Record<string, string | number>) =>
  i18next.t(`screens.maintenance.offCatalogue.${key}`, options);

/** One file of season 1. */
function file(episode: number, over: Partial<OffCatalogueFile> = {}): OffCatalogueFile {
  return {
    id: episode, name: `S01E${episode} - Demo.mkv`, folder: "tv/Demo/Saison 01", disk: "Disk1", sizeBytes: 1024 ** 3, season: 1,
    episode, lastEpisode: episode, nearby: [{ season: 1, episode: 10, title: "Last", airDate: null }], ...over,
  };
}

/** A show whose catalogue holds ten episodes and two specials. */
function show(...files: OffCatalogueFile[]): OffCatalogueShow {
  return {
    ref: { provider: "tvdb", providerId: "501" }, title: "Demo", year: 2020, catalogueReadAt: 1_798_000_000, files,
    seasons: [{ season: 0, episodes: 2, last: 2 }, { season: 1, episodes: 10, last: 10 }],
  };
}

/** A correction that is whole and can be undone. */
const CORRECTION: EpisodeCorrection = {
  id: 4, seen: "act-4", title: "Demo", before: "S01E12 - Demo.mkv", after: "S01E05 - Five.mkv", at: 1, state: "corrected", block: null, closable: false,
  formerNfo: true, stays: [], leaves: [], takenBy: null, ref: { provider: "tvdb", providerId: "502" },
};

/** What the server refuses a correction with. */
const refusedBy = (reason: string) =>
  Object.assign(new Error("refused"), { status: 409, code: "library.correction_refused", params: { reason } });

/** The fifth episode of season 1. */
const FIFTH = { season: 1, episode: 5, lastEpisode: 5 };

let client: QueryClient;

/** The queue's markup over what the server answered. */
function drawn(
  shows: OffCatalogueShow[],
  left: { accepted?: OffCatalogueShow[]; compared?: number; uncompared?: number; unplaced?: UnplacedShow[]; corrections?: EpisodeCorrection[] } = {},
): string {
  client.setQueryData(offCatalogueQuery.queryKey, { shows, accepted: [], compared: 1, uncompared: 0, unplaced: [], corrections: [], ...left });
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(OffCatalogue)));
}

beforeEach(() => {
  for (const list of [opened, toasts, sent]) list.length = 0;
  answer = { episodes: 1 };
  client = new QueryClient();
});

describe("the episodes the catalogue does not know", () => {
  it("draws each file with its number and what the catalogue holds near it, and says when there is none", () => {
    expect(drawn([])).toContain(say("empty"));
    const html = drawn([show(file(12))]);
    expect(html).toContain("S01E12 - Demo.mkv");
    expect(html).toContain("S01E10 Last");
    expect(html).toContain(written(say("catalogueReadAt", { date: dayOf(1_798_000_000) })));
    expect(html).toContain(written(say("right")));
  });

  it("says that nothing was compared, never that all is known, where no show was", () => {
    const html = drawn([], { compared: 0 });
    expect(html).toContain(written(say("nothingCompared")));
    expect(html).not.toContain(written(say("empty")));
  });

  it("draws twenty files of a season and offers the rest", () => {
    const files = Array.from({ length: 45 }, (_, at) => file(11 + at));
    const html = drawn([show(...files)]);
    expect(html.match(/data-part="off-catalogue\/file"/g)).toHaveLength(20);
    expect(html).toContain(say("more", { count: 25 }));
  });

  it("answers for one file at once, and takes it back from the message", async () => {
    accept(client, show(file(12)), [file(12)], "one");
    await vi.waitFor(() => expect(toasts.some((one) => one.undo !== undefined)).toBe(true));
    const episodes = [{ ref: { provider: "tvdb", providerId: "501" }, season: 1, episode: 12, lastEpisode: 12, name: "S01E12 - Demo.mkv", sizeBytes: 1024 ** 3 }];
    expect(sent).toEqual([{ address: "/api/v1/library/off-catalogue/accept", body: { episodes, accepted: true } }]);
    toasts.find((one) => one.undo !== undefined)?.undo?.();
    await vi.waitFor(() => expect(sent.at(-1)?.body).toEqual({ episodes, accepted: false }));
  });

  it("takes back once what is undone while the list is still read, and says at the tap that it was taken", async () => {
    let readAgain = () => undefined as void;
    const reading = vi.spyOn(client, "invalidateQueries").mockReturnValueOnce(new Promise((resolve) => { readAgain = () => resolve(); }));
    accept(client, show(file(12)), [file(12)], "one");
    await vi.waitFor(() => expect(reading).toHaveBeenCalled());

    toasts.at(-1)?.undo?.();
    expect(toasts.at(-1)).toEqual({ message: say("takingBack"), standing: true });
    expect(sent).toHaveLength(1);
    readAgain();

    await vi.waitFor(() => expect(toasts.at(-1)?.message).toBe(say("takenBack", { count: 1 })));
    expect(sent.map((one) => (one.body as { accepted: boolean }).accepted)).toEqual([true, false]);
  });

  it("asks before it answers for several", () => {
    accept(client, show(file(12), file(13)), [file(12), file(13)], "Demo");
    expect(sent).toHaveLength(0);
    expect(opened[0].heading).toBe(say("confirm.heading", { count: 2 }));
  });

  it("says that the outcome is not known when nothing answers, or the server breaks down, and reads the list again", async () => {
    const acts = [
      async () => accept(client, show(file(12)), [file(12)], "one"),
      async () => takeBack(client, show(file(12)), [file(12)]),
      async () => correct(client, show(file(12)), file(12), FIFTH, "state-1"),
      async () => undo(client, CORRECTION),
    ];
    for (const failure of [new TypeError("Failed to fetch"), Object.assign(new Error("breakdown"), { status: 500, code: "internal" })]) {
      for (const act of acts) {
        // A MOMENT LATER: a tap just after the answer belongs to the gesture before it.
        forgetGestures();
        toasts.length = 0;
        answer = failure;
        const read = vi.spyOn(client, "invalidateQueries");
        await act();
        await vi.waitFor(() => expect(toasts.at(-1)?.message).toBe(say("unknown")));
        await vi.waitFor(() => expect(read).toHaveBeenCalled());
        read.mockRestore();
        // The act lets go once the list is read again: the next one leaves only then.
        await new Promise((resolve) => setTimeout(resolve, 0));
      }
    }
  });

  it("still says why the server refused", async () => {
    answer = Object.assign(new Error("refused"), { status: 409, code: "library.folders_changed" });
    accept(client, show(file(12)), [file(12)], "one");
    await vi.waitFor(() => expect(toasts.at(-1)?.message).toBe(i18next.t("refusals.library.folders_changed")));
  });

  it("leads to the sheet of every show it names, by its own id", () => {
    const html = drawn([show(file(12))], { accepted: [{ ...show(file(13)), ref: { provider: "tmdb", providerId: "77" } }] });
    const links = [...html.matchAll(/data-mediasheet="Demo" data-provider="(\w+)" data-provider-id="(\d+)" data-kind="show"/g)];
    expect(links.map((one) => one.slice(1, 3))).toEqual([["tvdb", "501"], ["tmdb", "77"]]);
  });

  it("draws the acts on a whole show apart from each other, never touching", () => {
    const html = drawn([show(file(12), file(13, { season: 2 }))], { accepted: [show(file(14), file(15))] });
    const groups = [...html.matchAll(/<div class="([^"]*)" data-part="off-catalogue\/show-acts">(.*?)<\/div>/g)];
    expect(groups).toHaveLength(2);
    for (const [, look, acts] of groups) {
      expect(look).toMatch(/\bgap-\d/);
      expect(acts.match(/<(button|a) /g)).toHaveLength(2);
    }
  });

  it("says how many shows are not compared, and lists what was said right", () => {
    expect(drawn([])).not.toContain("off-catalogue/uncompared");
    const html = drawn([], { accepted: [show(file(12), file(13))], uncompared: 3 });
    expect(html).toContain(written(say("uncompared", { count: 3 })));
    expect(html).toContain(written(say("acceptedTitle")));
    expect(html.match(new RegExp(written(say("takeBack")) + "<", "g"))).toHaveLength(2);
    expect(html).toContain(written(say("takeBackShow", { count: 2 })));
  });

  it("takes back what was said right", async () => {
    takeBack(client, show(file(12)), [file(12)]);
    await vi.waitFor(() => expect(sent.at(-1)?.body).toMatchObject({ accepted: false, episodes: [{ season: 1, episode: 12 }] }));
  });

  it("answers for the two files of one episode together, and counts both before", async () => {
    const twins = [file(12), file(12, { id: 99, name: "S01E12 - Twin.mkv" })];
    accept(client, show(...twins, file(13)), [twins[0]], "one");
    expect(opened[0].heading).toBe(say("confirm.heading", { count: 2 }));
    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(sent.at(-1)?.body).toMatchObject({ episodes: [{ name: "S01E12 - Demo.mkv" }, { name: "S01E12 - Twin.mkv" }] }));
  });

});

describe("the videos no episode holds", () => {
  it("are listed with where they are, no answer asked, and the queue is not said empty", () => {
    const files = [{ id: 7, name: "Demo.S01E11.WEB.mkv", folder: "tv/Demo/Demo.S01E11.WEB", disk: "Disk1", sizeBytes: 1024 ** 3 }];
    const markup = drawn([], { unplaced: [{ ref: null, title: "Demo", year: 2020, files }] });
    expect(markup).toContain(say("unplacedTitle"));
    expect(markup).toContain("Demo.S01E11.WEB.mkv");
    expect(markup).toContain("Disk1 · tv/Demo/Demo.S01E11.WEB");
    expect(markup).not.toContain(written(say("empty")));
    expect(markup).not.toContain(say("right"));
  });
});

describe("the correction of an episode", () => {
  it("sends what the preview showed, once, and says the new name", async () => {
    answer = { status: "done", act: null, correction: 4, title: "Demo", name: "S01E05 - Five.mkv", files: 2, leaves: [] };
    expect(targetOf("1", "5", file(12))).toEqual(FIFTH);
    const act = () => correct(client, show(file(12)), file(12), FIFTH, "state-1");
    await Promise.all([act(), act()]);
    expect(sent).toEqual([{ address: "/api/v1/library/off-catalogue/12/correct", body: { ...FIFTH, seen: "state-1" } }]);
    expect(toasts.at(-1)?.message).toBe(say("corrected", { name: "S01E05 - Five.mkv" }));
  });

  it("reads the preview again after a refusal", async () => {
    const preview = ["/api/v1/library/off-catalogue/12/correction", "season=1&episode=5&lastEpisode=5"];
    client.setQueryData(preview, { seen: "state-1" });
    answer = refusedBy("name_taken");
    await correct(client, show(file(12)), file(12), FIFTH, "state-1");
    expect(toasts.at(-1)?.message).toBe(say("block.name_taken"));
    expect(client.getQueryState(preview)?.isInvalidated).toBe(true);
  });

  it("says on the form that another show is not handled here", () => {
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client },
      createElement(CorrectionForm, { show: show(file(12)), file: file(12) })));
    expect(html).toContain(written(say("form.search")));
    expect(html).toContain(written(say("form.showSame", { title: "Demo" })));
  });

  it("keeps the count of a file of several episodes, and waits for a whole number", () => {
    expect(targetOf("0", "1", file(12, { lastEpisode: 13 }))).toEqual({ season: 0, episode: 1, lastEpisode: 2 });
    for (const typed of ["", "a", "1.5"]) expect(targetOf("1", typed, file(12))).toBeNull();
    expect(targetOf("", "1", file(12))).toBeNull();
  });

  it("shows every new name, or why there is none", () => {
    const preview: CorrectionPreview = {
      title: "Demo", episodes: ["Five"], folder: "tv/Demo/Saison 01", rewritesNfo: true, seen: "s", block: null, takenBy: null, replacesNfo: null, holds: [], copiesTo: null, newFolder: null, newFolderDisk: null, left: ["a.nfo"],
      renames: [{ before: "a.mkv", after: "b.mkv" }, { before: "a.srt", after: "b.srt" }],
    };
    const html = renderToStaticMarkup(createElement(PreviewLines, { preview }));
    for (const name of ["a.mkv", "→ b.mkv", "a.srt", "→ b.srt", written(say("left", { count: 1, names: "a.nfo" })), written(say("watched"))])
      expect(html).toContain(name);
    const held = renderToStaticMarkup(createElement(PreviewLines, { preview: { ...preview, renames: [], block: "episode_held" } }));
    expect(held).toContain("role=\"alert\"");
    expect(held).not.toContain("b.mkv");
    expect(html).not.toContain(written(say("replacesNfo", { name: "b.nfo" })));
    expect(renderToStaticMarkup(createElement(PreviewLines, { preview: { ...preview, replacesNfo: "b.nfo" } })))
      .toContain(written(say("replacesNfo", { name: "b.nfo" })));
  });

  it("says the folder made for a show the library does not hold, and on which disk", () => {
    const preview: CorrectionPreview = {
      title: "Nova", episodes: ["Two"], folder: "tv/Nova (2022)/Saison 01", rewritesNfo: false, seen: "s", block: null, takenBy: null,
      replacesNfo: null, holds: [], copiesTo: null, left: [], renames: [{ before: "a.mkv", after: "b.mkv" }],
      newFolder: "tv/Nova (2022)", newFolderDisk: "Disk2",
    };
    const words = written(say("newFolder", { folder: "tv/Nova (2022)", disk: "Disk2" }));
    expect(renderToStaticMarkup(createElement(PreviewLines, { preview }))).toContain(words);
    expect(renderToStaticMarkup(createElement(PreviewLines, { preview: { ...preview, newFolder: null, newFolderDisk: null } })))
      .not.toContain(words);
  });

  it("names the file that bears the name, in the preview, in the refusal and on a blocked undo", async () => {
    const words = say("takenBy", { name: "b.nfo" });
    const preview: CorrectionPreview = {
      title: "Demo", episodes: ["Five"], folder: "", rewritesNfo: false, seen: "", block: "name_taken", takenBy: "b.nfo", replacesNfo: null,
      left: [], renames: [], holds: [], copiesTo: null, newFolder: null, newFolderDisk: null,
    };
    expect(renderToStaticMarkup(createElement(PreviewLines, { preview }))).toContain(written(words));
    expect(drawn([], { corrections: [{ ...CORRECTION, block: "name_taken", takenBy: "b.nfo", closable: true }] }))
      .toContain(written(say("undoBlocked", { reason: words })));
    answer = Object.assign(new Error("refused"),
      { status: 409, code: "library.correction_refused", params: { reason: "name_taken", name: "b.nfo" } });
    await undo(client, CORRECTION);
    expect(toasts.at(-1)?.message).toBe(words);
  });

  it.each(["undo", "dismiss"] as const)("says that a correction ended elsewhere is over, and reads the list again: %s", async (act) => {
    client.setQueryData(offCatalogueQuery.queryKey, { shows: [], accepted: [], compared: 1, uncompared: 0, unplaced: [], corrections: [CORRECTION] });
    answer = Object.assign(new Error("refused"), { status: 404, code: "library.correction_gone" });
    if (act === "undo") await undo(client, CORRECTION);
    else {
      dismiss(client, CORRECTION);
      opened.at(-1)?.actions?.find((one) => one.tone === "primary")?.run?.();
    }
    await vi.waitFor(() => expect(toasts.at(-1)?.message).toBe(i18next.t("refusals.library.correction_gone")));
    expect(toasts.at(-1)?.message).not.toBe(i18next.t("refusals.media.not_found"));
    await vi.waitFor(() => expect(client.getQueryState(offCatalogueQuery.queryKey)?.isInvalidated).toBe(true));
  });

  it("says that a file renamed or accepted elsewhere waits no more, never an unknown medium", async () => {
    client.setQueryData(offCatalogueQuery.queryKey, { shows: [], accepted: [], compared: 1, uncompared: 0, unplaced: [], corrections: [] });
    answer = Object.assign(new Error("refused"), { status: 404, code: "library.file_not_waiting" });
    await correct(client, show(file(12)), file(12), { season: 1, episode: 5, lastEpisode: 5 }, "seen");
    expect(toasts.at(-1)?.message).toBe(i18next.t("refusals.library.file_not_waiting"));
    expect(toasts.at(-1)?.message).not.toBe(i18next.t("refusals.media.not_found"));
    expect(client.getQueryState(offCatalogueQuery.queryKey)?.isInvalidated).toBe(true);
  });

  it("words every reason a correction is refused", () => {
    const reasons = Object.keys(i18next.getResource("fr", "translation", "screens.maintenance.offCatalogue.block") as object);
    const asked = contract.components.schemas.EpisodeCorrection.properties.block.enum.filter((one) => one !== null);
    expect(reasons.sort()).toEqual([...asked].sort());
    for (const reason of asked)
      expect(refusalWords(refusedBy(reason), "screens.maintenance.offCatalogue.refused")).toBe(say(`block.${reason}`));
  });

  it("offers the undo of a whole correction, and no closing", () => {
    const html = drawn([], { corrections: [CORRECTION] });
    expect(html).toContain(say("undo"));
    expect(html).not.toContain('disabled=""');
    expect(html).not.toContain(say("dismiss.act"));
    expect(html).toContain(written(say("latelyHint")));
  });

  it("says why the undo waits, and offers no closing", () => {
    const html = drawn([], { corrections: [{ ...CORRECTION, block: "disk_unreachable" }] });
    expect(html).toContain('disabled=""');
    expect(html).toContain(written(say("noUndo", { reason: say("block.disk_unreachable") })));
    expect(html).not.toContain(say("dismiss.act"));
  });

  it("offers the closing of one whose undo is blocked, and says how the place is freed only when it can be", () => {
    const taken = drawn([], { corrections: [{ ...CORRECTION, block: "name_taken", closable: true }] });
    expect(taken).toContain(written(say("undoBlocked", { reason: say("block.name_taken") })));
    expect(taken).toContain(say("dismiss.act"));
    const gone = drawn([], { corrections: [{ ...CORRECTION, block: "replaced", closable: true }] });
    expect(gone).toContain(written(say("undoGone", { reason: say("block.replaced") })));
  });

  it("says one is under way, with nothing to tap", () => {
    const html = drawn([], { corrections: [{ ...CORRECTION, state: "under_way", ref: null }] });
    expect(html).toContain(say("correcting"));
    expect(html).not.toContain("<button");
  });

  it("says where each file of a stopped one is, or that it is not known", () => {
    const stays = ["tv/Demo/S01E05 - Five.mkv", "tv/Demo/S01E12 - Demo.srt"];
    const html = drawn([], { corrections: [{ ...CORRECTION, state: "stopped", stays }] });
    expect(html).toContain(written(say("stopped")));
    for (const place of stays) expect(html).toContain(place);
    expect(html).toContain(say("undo"));
    expect(html).toContain(written(say("stoppedNext")));
    const unread = drawn([], { corrections: [{ ...CORRECTION, state: "stopped", stays: null, block: "unreadable" }] });
    expect(unread).toContain(written(say("staysUnknown")));
    expect(unread).not.toContain(say("dismiss.act"));
    expect(unread).not.toContain(written(say("stoppedNext")));
  });

  it("says before and after the undo which sheet it leaves", async () => {
    const one = { ...CORRECTION, leaves: ["S01E05 - Five.nfo"] };
    expect(drawn([], { corrections: [one] })).toContain(written(say("undoLeaves", { names: "S01E05 - Five.nfo" })));
    answer = { status: "done", act: null, correction: 4, title: "Demo", name: one.before, files: 1, leaves: one.leaves };
    await undo(client, one);
    expect(sent.at(-1)).toEqual({ address: "/api/v1/library/off-catalogue/corrections/4/undo", body: { seen: "act-4" } });
    expect(toasts.at(-1)?.message).toBe(`${say("undone", { name: one.before })} ${say("undoneLeaves", { names: "S01E05 - Five.nfo" })}`);
  });

  it("closes only once it has said what is lost and where the files are", async () => {
    const blocked = { ...CORRECTION, state: "stopped" as const, block: "replaced" as const, closable: true, stays: ["tv/Demo/S01E12 - Demo.srt"] };
    dismiss(client, blocked);
    expect(sent).toHaveLength(0);
    for (const words of [say("dismiss.formerNfo"), blocked.stays[0]]) expect(JSON.stringify(opened[0].body)).toContain(words);
    dismiss(client, { ...blocked, formerNfo: false });
    expect(JSON.stringify(opened[1].body)).not.toContain(say("dismiss.formerNfo"));
    answer = { status: "done", act: null, correction: 4 };
    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(toasts.at(-1)?.message).toBe(say("dismissed")));
    // WHAT THE LINE SHOWED GOES WITH THE NUMBER: a page asleep since would close another file's correction.
    expect(sent.at(-1)).toEqual({ address: "/api/v1/library/off-catalogue/corrections/4/dismiss", body: { seen: "act-4" } });
  });

  it("says an act that waits is queued, never done", async () => {
    const queued = (verb: string) => i18next.t("acts.taken", { what: i18next.t(`acts.what.${verb}`), title: "Demo" });
    answer = { status: "queued", act: "act-1", correction: null, title: null, name: null, files: 0, leaves: [] };
    await correct(client, show(file(12)), file(12), FIFTH, "state-1");
    expect(toasts.at(-1)?.message).toBe(queued("correct_episode"));
    await undo(client, CORRECTION);
    expect(toasts.at(-1)?.message).toBe(queued("undo_correction"));
    // A MOMENT LATER: a tap just after the answer belongs to the gesture before it.
    forgetGestures();
    dismiss(client, CORRECTION);
    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(toasts.at(-1)?.message).toBe(queued("close_correction")));
  });

  it("reads the follows again: their count of episodes moved", async () => {
    answer = { status: "done", act: null, correction: 4, title: "Demo", name: "a", files: 1, leaves: [] };
    client.setQueryData(["/api/v1/acquisition/followed"], []);
    await undo(client, CORRECTION);
    expect(client.getQueryState(["/api/v1/acquisition/followed"])?.isInvalidated).toBe(true);
  });

  it("leads to the sheet of the show, and draws the corrections twenty at a time", () => {
    const html = drawn([], { corrections: Array.from({ length: 45 }, (_, id) => ({ ...CORRECTION, id })) });
    expect(html).toContain('data-mediasheet="Demo" data-provider="tvdb" data-provider-id="502"');
    expect(html.match(/data-part="off-catalogue\/correction"/g)).toHaveLength(20);
    expect(html).toContain(say("moreCorrections", { count: 25 }));
    expect(drawn([], { corrections: [{ ...CORRECTION, ref: null }] })).not.toContain("data-mediasheet");
  });
});

// « Renommer » tapped just after the last key did nothing, and nothing said why (dev, 2026-12-28).
it("says the new names are being read from the last key typed until they are held", () => {
  const target = { season: 1, episode: 3, lastEpisode: 3 };
  expect(isReading(target, false, false)).toBe(true);
  expect(isReading(target, true, true)).toBe(true);
  expect(isReading(target, true, false)).toBe(false);
  expect(isReading(null, false, false)).toBe(false);
});

// The hint is of an empty list: a re-read that fails keeps the seasons read before, and they are still offered.
it("says no season can be read only where none is listed", () => {
  const listed = { seasons: [{ number: 1 }] };
  expect(listsNoSeason({ isFetching: false, isError: true, data: listed })).toBe(false);
  expect(listsNoSeason({ isFetching: false, isError: true })).toBe(true);
  expect(listsNoSeason({ isFetching: false, isError: false, data: { seasons: [] } })).toBe(true);
  expect(listsNoSeason({ isFetching: true, isError: true })).toBe(false);
  expect(listsNoSeason({ isFetching: false, isError: false })).toBe(false);
});
