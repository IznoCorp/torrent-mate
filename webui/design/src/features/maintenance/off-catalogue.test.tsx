// The episodes the catalogue does not know: the facts are drawn, « it is right » asks before it answers for many, and
// everything is sent as it was shown.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { dayOf } from "../../lib/clock";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { Message } from "../../ui/toast";
import type { OffCatalogueFile, OffCatalogueShow, UnplacedShow } from "./off-catalogue-acts";

const opened: DialogDescriptor[] = [];
const toasts: Message[] = [];
const sent: { address: string; body: unknown }[] = [];
/** What the write answers, or throws when it is an error. */
let answer: unknown;

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  sharedQueryClient: undefined,
  read: async () => ({ shows: [], accepted: [], uncompared: 0 }),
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

const { accept, offCatalogueQuery, takeBack } = await import("./off-catalogue-acts");
const { OffCatalogue } = await import("./off-catalogue");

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

let client: QueryClient;

/** The queue's markup over what the server answered. */
function drawn(
  shows: OffCatalogueShow[], left: { accepted?: OffCatalogueShow[]; uncompared?: number; unplaced?: UnplacedShow[] } = {},
): string {
  client.setQueryData(offCatalogueQuery.queryKey, { shows, accepted: [], uncompared: 0, unplaced: [], ...left });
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
      expect(acts.match(/<button/g)).toHaveLength(2);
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
