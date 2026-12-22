// The re-scrape's toast tells the truth about the machine (dev pass N5, row 576).
//
// WHAT MAKES THIS NON-VACUOUS. The server answers `queued: true` to EVERY fresh
// ask, because a request is always in the queue for the instant before the
// supervisor admits it. « En file — pipeline en cours » is therefore true only
// when a pipeline really works at the moment of the ask; on an idle machine the
// re-scrape starts at once, runs its own two seconds and ends, and the sentence
// was a lie the operator read after the sheet had already moved. The same
// `queued: true` answer is given in both legs: only the pipeline's state, read
// before the ask, can tell the two sentences apart.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";

const shown: string[] = [];
let pipelineState: string | Error = "idle";

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  isRequestFailure: () => false,
  read: async () => {
    if (pipelineState instanceof Error) throw pipelineState;
    return { state: pipelineState, steps: [], last: null };
  },
  send: async () => ({ provider: "tmdb", providerId: "14337", queued: true, runUid: "r-1" }),
}));
vi.mock("../../lib/held-identity", () => ({
  asMediaKind: () => undefined,
  heldIdentity: () => ({ ids: { tmdb: "14337" }, kind: undefined }),
  mediaReadPath: () => "/api/v1/media/tmdb/14337/rescrape",
  providerAddress: () => ({ provider: "tmdb", id: "14337" }),
}));
vi.mock("../../lib/shell-doors", () => ({
  panel: undefined,
  screens: undefined,
  toast: { show: ({ message }: { message: string }) => shown.push(message) },
}));
vi.mock("../../app/popover-host", () => ({ popover: undefined }));
vi.mock("./popover-episode", () => ({ episodeSaying: () => null }));

const verbs = new Map<string, (title: string) => void>();
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, handler: (title: string) => void) => verbs.set(name, handler),
}));

const { installMediaVerbs } = await import("./media-verbs");

const TITLE = "The Cosby Mysteries"; // french-ok: a media title, the fixture's own

/** Presses « Re-scraper » and waits for the toast it shows. */
async function press(): Promise<void> {
  verbs.get("rescrape")?.(TITLE);
  await vi.waitFor(() => expect(shown.length).toBe(1));
}

describe("the re-scrape's toast", () => {
  beforeEach(() => {
    shown.length = 0;
    installMediaVerbs(new QueryClient());
  });

  it("says the ask is under way when the pipeline is idle, whatever `queued` says", async () => {
    pipelineState = "idle";
    await press();
    expect(shown).toEqual([i18next.t("verbs.media.rescrapeAsked", { title: TITLE })]);
  });

  it("says the ask is in file while a pipeline really runs", async () => {
    pipelineState = "running";
    await press();
    expect(shown).toEqual([i18next.t("verbs.media.rescrapeQueued", { title: TITLE })]);
  });

  it("keeps the server's word when the pipeline's state cannot be read", async () => {
    pipelineState = new Error("offline");
    await press();
    expect(shown).toEqual([i18next.t("verbs.media.rescrapeQueued", { title: TITLE })]);
  });
});
