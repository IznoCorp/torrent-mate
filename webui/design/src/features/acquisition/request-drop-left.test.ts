// « Abandonner la demande » on a download complete the arrival watch will never take: the one act of the
// interface that ends such a request (it stood in « À traiter » with no way out but qBittorrent).
//
// WHAT MAKES THIS NON-VACUOUS. The grabbed card was refused whole by the grab test; here it is offered for a
// film or a one-off the caller alone asked, never for a show's follow (its episode is not the follow), never for
// a download still on its way, and the confirmation says the torrent stays, never « rien n'a été téléchargé ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";

const opened: DialogDescriptor[] = [];
const verbs = new Map<string, (value: string, element: HTMLElement) => void>();

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  read: async () => [],
  send: async () => undefined,
  isRequestFailure: () => false,
  sharedQueryClient: { getQueriesData: () => [], invalidateQueries: async () => undefined },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: () => undefined },
  panel: { close: () => undefined },
  icons: { trash: "trash" },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => void verbs.set(name, act),
}));

const { droppableRequestKey, requestDropCardAct } = await import("./request-drop");

const ME = "me";

/**
 * A grabbed film whose complete download waits on « arrivé » for a reason.
 *
 * @param reason The reason its rung carries.
 * @returns The card.
 */
function left(reason: string) {
  return {
    journeyId: null,
    ids: { tmdb: 603 },
    kind: "movie",
    requesters: [{ id: ME, via: "follow" }],
    ladder: [
      { rung: "grabbed", state: "done" },
      { rung: "downloading", state: "done" },
      { rung: "arrived", state: "waiting", reason, resumes: "hand" },
    ],
  };
}

beforeEach(() => {
  opened.length = 0;
});

describe("« Abandonner la demande » on a download that will never be filed", () => {
  it.each(["kept_for_seeding", "not_own", "already_taken", "superseded"])("is offered on a film left for %s", (reason) => {
    expect(droppableRequestKey(left(reason), ME)).toBe("tmdb:603");
  });

  it("is offered on a one-off season, by its key", () => {
    const season = { ...left("kept_for_seeding"), ids: { tvdb: 42 }, kind: "show", requesters: [{ id: ME, via: "request" }] };

    expect(droppableRequestKey(season, ME)).toBe("tvdb:42");
  });

  it("is not offered on a show's follow: one episode is not the follow", () => {
    const episode = { ...left("kept_for_seeding"), ids: { tvdb: 42 }, kind: "show" };

    expect(droppableRequestKey(episode, ME)).toBeNull();
  });

  it.each(["followRemoved", "requestRemoved"])("is offered on a show whose %s: nothing of it stands but this request", (via) => {
    const episode = { ...left("kept_for_seeding"), ids: { tvdb: 42 }, kind: "show", requesters: [{ id: ME, via }] };

    expect(droppableRequestKey(episode, ME)).toBe("tvdb:42");
    expect(droppableRequestKey({ ...episode, ladder: [{ rung: "downloading", state: "now" }] }, ME)).toBeNull();
  });

  it("is not offered while the download is on its way", () => {
    const coming = { ...left("kept_for_seeding"), ladder: [{ rung: "grabbed", state: "done" }, { rung: "downloading", state: "now" }] };

    expect(droppableRequestKey(coming, ME)).toBeNull();
  });

  it("is not offered to a co-requester", () => {
    const shared = { ...left("not_own"), requesters: [{ id: ME, via: "follow" }, { id: "other", via: "follow" }] };

    expect(droppableRequestKey(shared, ME)).toBeNull();
  });

  it("says the torrent stays, never that nothing was downloaded", () => {
    const foot = requestDropCardAct(left("kept_for_seeding"), "Matrix", ME);
    expect(foot?.attributes?.["data-left-download"]).toBe("1");

    verbs.get("request-drop")?.("Matrix", { dataset: { followKey: "tmdb:603", leftDownload: "1" } } as unknown as HTMLElement);

    const body = JSON.stringify(opened[0]?.body);
    expect(body).toContain(i18next.t("verbs.acquisition.requestDrop.bodyAfterLeft"));
    expect(body).not.toContain(i18next.t("verbs.acquisition.requestDrop.bodyAfter"));
  });

  it.each([[false], [true]])("speaks of what will be, not of what is done, and elides before the title (left: %s)", async (leftDownload) => {
    await i18next.changeLanguage("fr");
    verbs.get("request-drop")?.("Avatar 5", {
      dataset: { followKey: "tmdb:603", ...(leftDownload ? { leftDownload: "1" } : {}) },
    } as unknown as HTMLElement);

    const paragraph = (opened.at(-1)?.body as { runs: { text: string; strong?: boolean }[] }[])[0].runs;
    const said = paragraph.map((run) => run.text).join("");
    // french-ok: the sentence of the question, elided
    expect(said).toContain("La demande d'Avatar 5 sera abandonnée");
    expect(said).not.toContain("est abandonnée"); // french-ok: the sentence that said it done
    expect(paragraph.find((run) => run.strong)?.text).toBe("Avatar 5");
  });
});
