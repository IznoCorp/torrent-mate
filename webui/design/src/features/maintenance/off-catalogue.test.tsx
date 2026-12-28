// The episodes the catalogue does not know: the facts are drawn, « it is right » asks before it answers for many, and
// a correction sends exactly what its preview showed.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { dayOf } from "../../lib/clock";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { Message } from "../../ui/toast";
import type { EpisodeCorrection, OffCatalogueFile, OffCatalogueShow } from "./off-catalogue-acts";

const opened: DialogDescriptor[] = [];
const toasts: Message[] = [];
const sent: { address: string; body: unknown }[] = [];
/** What the write answers, or throws when it is an error. */
let answer: unknown;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  sharedQueryClient: undefined,
  read: async () => ({ shows: [], accepted: [], uncompared: 0, corrections: [] }),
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
const { PreviewLines, targetOf } = await import("./off-catalogue-form");
const { refusalWords } = await import("../../lib/refusal");

const say = (key: string, options?: Record<string, string | number>) =>
  i18next.t(`screens.maintenance.offCatalogue.${key}`, options);

/** One file of season 1. */
function file(episode: number, over: Partial<OffCatalogueFile> = {}): OffCatalogueFile {
  return {
    id: episode, name: `S01E${episode} - Demo.mkv`, folder: "tv/Demo/Saison 01", disk: "Disk1", sizeBytes: 1024 ** 3, season: 1,
    episode, lastEpisode: episode, nearby: [{ season: 1, episode: 10, title: "Last", airDate: null }], reachable: true, ...over,
  };
}

/** A show whose catalogue holds ten episodes and two specials. */
function show(...files: OffCatalogueFile[]): OffCatalogueShow {
  return {
    ref: { provider: "tvdb", providerId: "501" }, title: "Demo", year: 2020, catalogueReadAt: 1_798_000_000, files,
    seasons: [{ season: 0, episodes: 2, last: 2 }, { season: 1, episodes: 10, last: 10 }],
  };
}

const CORRECTION: EpisodeCorrection = {
  id: 4, title: "Demo", newTitle: "Demo", before: "S01E12 - Demo.mkv", after: "S01E05 - Five.mkv", at: 1, whole: true, block: null, stays: [],
  ref: { provider: "tvdb", providerId: "502" },
};
let client: QueryClient;

/** The queue's markup over what the server answered. */
function drawn(
  shows: OffCatalogueShow[], corrections: EpisodeCorrection[] = [], left: { accepted?: OffCatalogueShow[]; uncompared?: number } = {},
): string {
  client.setQueryData(offCatalogueQuery.queryKey, { shows, accepted: [], uncompared: 0, corrections, ...left });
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

  it("draws twenty files of a season and offers the rest", () => {
    const files = Array.from({ length: 45 }, (_, at) => file(11 + at));
    const html = drawn([show(...files)]);
    expect(html.match(/data-part="off-catalogue\/file"/g)).toHaveLength(20);
    expect(html).toContain(say("more", { count: 25 }));
  });

  it("closes the correction of a file whose disk is not there, and says so", () => {
    const html = drawn([show(file(12, { reachable: false }))]);
    expect(html).toContain(written(say("block.disk_unreachable")));
    expect(html.match(/disabled=""/g)).toHaveLength(1);
  });

  it("answers for one file at once, and takes it back from the message", async () => {
    accept(client, show(file(12)), [file(12)], "one");
    await vi.waitFor(() => expect(toasts.some((one) => one.undo !== undefined)).toBe(true));
    const episodes = [{ ref: { provider: "tvdb", providerId: "501" }, season: 1, episode: 12, lastEpisode: 12, name: "S01E12 - Demo.mkv", sizeBytes: 1024 ** 3 }];
    expect(sent).toEqual([{ address: "/api/v1/library/off-catalogue/accept", body: { episodes, accepted: true } }]);
    await vi.waitFor(() => {
      toasts.find((one) => one.undo !== undefined)?.undo?.();
      expect(sent.at(-1)?.body).toEqual({ episodes, accepted: false });
    });
  });

  it("asks before it answers for several", () => {
    accept(client, show(file(12), file(13)), [file(12), file(13)], "Demo");
    expect(sent).toHaveLength(0);
    expect(opened[0].heading).toBe(say("confirm.heading", { count: 2 }));
  });

  it("sends what the preview showed, once, and says the new name", async () => {
    answer = { status: "done", act: null, correction: 4, title: "Demo", name: "S01E05 - Five.mkv", files: 2 };
    const target = targetOf("1", "5", file(12), null);
    expect(target).toEqual({ season: 1, episode: 5, lastEpisode: 5, ref: null });
    if (target === null) return;
    const act = () => correct(client, show(file(12)), file(12), target, "state-1");
    await Promise.all([act(), act()]);
    expect(sent).toEqual([{ address: "/api/v1/library/off-catalogue/12/correct", body: { ...target, seen: "state-1" } }]);
    expect(toasts.at(-1)?.message).toBe(say("corrected", { name: "S01E05 - Five.mkv" }));
  });

  it("says an act that waits is queued, never done", async () => {
    answer = { status: "queued", act: "act-1", correction: null, title: null, name: null, files: 0 };
    await undo(client, CORRECTION);
    expect(toasts.at(-1)?.message).toBe(i18next.t("acts.taken", { what: i18next.t("acts.what.undo_correction"), title: "Demo" }));
  });

  it("keeps the count of a file of several episodes, and waits for a whole number", () => {
    expect(targetOf("0", "1", file(12, { lastEpisode: 13 }), null)).toMatchObject({ season: 0, episode: 1, lastEpisode: 2 });
    for (const typed of ["", "a", "1.5"]) expect(targetOf("1", typed, file(12), null)).toBeNull();
    expect(targetOf("", "1", file(12), null)).toBeNull();
  });

  it("shows every new name, or why there is none", () => {
    const preview = {
      title: "Demo", episodes: ["Five"], folder: "tv/Demo/Saison 01", rewritesNfo: true, seen: "s", block: null, left: ["a.nfo"], folderDoubt: "other_title" as const, folderNfoTitle: "Lantern",
      renames: [{ before: "a.mkv", after: "b.mkv" }, { before: "a.srt", after: "b.srt" }],
    };
    const html = renderToStaticMarkup(createElement(PreviewLines, { preview }));
    for (const name of ["a.mkv", "→ b.mkv", "a.srt", "→ b.srt", written(say("left", { count: 1, names: "a.nfo" })), written(say("watched")), written(say("doubt.other_title", { title: "Lantern" }))]) expect(html).toContain(name);
    const held = renderToStaticMarkup(createElement(PreviewLines, { preview: { ...preview, renames: [], block: "episode_held" } }));
    expect(held).toContain("role=\"alert\"");
    expect(held).not.toContain("b.mkv");
  });

  it("words a refused correction by its reason", () => {
    const refusal = { status: 409, code: "library.correction_refused", params: { reason: "name_taken" } };
    expect(refusalWords(refusal, "screens.maintenance.offCatalogue.refused")).toBe(say("block.name_taken"));
  });

  it("words every reason a correction is refused, and sends no stopped one to a scan", () => {
    for (const block of ["replaced", "stopped", "other_medium", "name_too_long"])
      expect(i18next.exists(`screens.maintenance.offCatalogue.block.${block}`)).toBe(true);
    expect(say("block.stopped")).not.toBe(say("block.file_changed"));
  });

  it("says that the outcome is not known when nothing answers, or the server breaks down, and reads the list again", async () => {
    const target = targetOf("1", "5", file(12), null);
    if (target === null) return;
    const acts = [
      () => correct(client, show(file(12)), file(12), target, "state-1"),
      () => undo(client, CORRECTION),
      async () => accept(client, show(file(12)), [file(12)], "one"),
    ];
    for (const failure of [new TypeError("Failed to fetch"), Object.assign(new Error("breakdown"), { status: 500, code: "internal" })]) {
      for (const act of acts) {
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
    answer = Object.assign(new Error("refused"), { status: 409, code: "library.correction_refused", params: { reason: "seeding" } });
    await undo(client, CORRECTION);
    expect(toasts.at(-1)?.message).toBe(say("block.seeding"));
  });

  it("reads the follows again: their count of episodes moved", async () => {
    answer = { status: "done", act: null, correction: 4, title: "Demo", name: "a", files: 1 };
    client.setQueryData(["/api/v1/acquisition/followed"], []);
    await undo(client, CORRECTION);
    expect(client.getQueryState(["/api/v1/acquisition/followed"])?.isInvalidated).toBe(true);
  });

  it("leads to the sheet of every show it names, by its own id", () => {
    const html = drawn([show(file(12))], [CORRECTION], { accepted: [{ ...show(file(13)), ref: { provider: "tmdb", providerId: "77" } }] });
    const links = [...html.matchAll(/data-mediasheet="Demo" data-provider="(\w+)" data-provider-id="(\d+)" data-kind="show"/g)];
    expect(links.map((one) => one.slice(1, 3))).toEqual([["tvdb", "501"], ["tvdb", "502"], ["tmdb", "77"]]);
    expect(drawn([], [{ ...CORRECTION, ref: null }])).not.toContain("data-mediasheet");
  });

  it("draws the corrections twenty at a time, none left out", () => {
    const many = Array.from({ length: 45 }, (_, id) => ({ ...CORRECTION, id }));
    const html = drawn([], many);
    expect(html.match(/data-part="off-catalogue\/correction"/g)).toHaveLength(20);
    expect(html).toContain(say("moreCorrections", { count: 25 }));
  });

  it("says how many shows are not compared, and lists what was said right", () => {
    expect(drawn([])).not.toContain("off-catalogue/uncompared");
    const html = drawn([], [], { accepted: [show(file(12), file(13))], uncompared: 3 });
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

  it("closes a stopped correction once it has said where each file stays", async () => {
    const stopped = { ...CORRECTION, whole: false, block: "replaced" as const, stays: ["tv/Demo/S01E05 - Five.mkv", "tv/Demo/S01E12 - Demo.srt"] };
    expect(drawn([], [CORRECTION])).not.toContain(say("dismiss.act"));
    const html = drawn([], [stopped]);
    expect(html).toContain(say("dismiss.act"));
    for (const place of stopped.stays) expect(html).toContain(place);
    dismiss(client, stopped);
    expect(sent).toHaveLength(0);
    for (const place of stopped.stays) expect(JSON.stringify(opened[0].body)).toContain(place);
    answer = { correction: 4 };
    opened[0].actions[0].run?.();
    await vi.waitFor(() => expect(toasts.at(-1)?.message).toBe(say("dismissed")));
    expect(sent.at(-1)?.address).toBe("/api/v1/library/off-catalogue/corrections/4/dismiss");
  });

  it("offers the undo of a correction, and says why there is none", () => {
    expect(drawn([], [CORRECTION])).not.toContain('disabled=""');
    const html = drawn([], [{ ...CORRECTION, block: "file_changed", whole: false }]);
    expect(html).toContain('disabled=""');
    expect(html).toContain(written(say("stopped")));
  });
});
