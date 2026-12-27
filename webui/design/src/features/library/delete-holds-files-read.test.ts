// Dev audit 2 (E6), still there after the first fix (proof pass 2026-12-22): the server's own
// `LibraryItemsDeleted` event invalidates every media read (`features/media/live.ts`), and the
// open sheet — still mounted while the deletion answers — asked `/files` of a folder that was
// gone: a 404 `media.not_found` in the console of a healthy deletion. A files read of a medium
// being deleted is not asked again, whichever path asks, and in whichever order the event and
// the answer arrive.
import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const SENT = vi.hoisted(() => ({ held: Symbol("held") }));
const answers: { release: () => void; refuse: () => void; held: () => void; answer: (media: unknown[]) => void }[] = [];
let outcome = "deleted";

vi.mock("../../lib/query-client", () => ({
  HELD: SENT.held,
  isRequestFailure: () => false,
  read: async () => undefined,
  send: () =>
    new Promise((resolve, reject) => {
      answers.push({
        release: () => resolve({ media: [{ ref: { provider: "tmdb", providerId: "775" }, outcome, reason: null, owedUntil: null }] }),
        refuse: () => reject(new Error("refused")),
        held: () => resolve(SENT.held),
        answer: (media) => resolve({ media }),
      });
    }),
}));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: () => undefined } }));

// The namespace, not a destructuring: `deleteLibraryItems` is a live binding filled at install.
const library = await import("./queries");
const { mediaFilesObserved, mediaFilesQuery, releaseFilesRead } = await import("../../lib/media-files");
const { useMediaFiles } = await import("../media/queries");

const MEDIUM = { provider: "tmdb", providerId: "775" } as const;

/** A sheet mounted on the film's files read, as `useMediaFiles` observes it. */
async function mountedSheet() {
  const client = new QueryClient();
  library.installLibraryDelete(client);
  const asked = vi.fn(async () => ({ videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 0 }));
  // A sheet opened afresh releases what a past deletion held, as `useMediaFiles` does on mount.
  releaseFilesRead(mediaFilesQuery(MEDIUM).queryKey);
  const observer = new QueryObserver(client, { ...mediaFilesObserved(MEDIUM, true), queryFn: asked });
  const unsubscribe = observer.subscribe(() => undefined);
  await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
  return { client, asked, unsubscribe };
}

describe("the files read of a medium being deleted", () => {
  it("is not asked when the deletion event reaches the sheet before the answer", async () => {
    outcome = "deleted";
    const { client, asked, unsubscribe } = await mountedSheet();

    const deleting = library.deleteLibraryItems?.([{ title: "Voyage", ref: MEDIUM }]);
    // THE LIVE RULE'S OWN CALL, while the request is still out.
    await client.invalidateQueries({ queryKey: ["/api/v1/media"] });
    answers.shift()?.release();
    await deleting;
    // AND AGAIN once the answer is in: the event may come after it.
    await client.invalidateQueries({ queryKey: ["/api/v1/media"] });
    unsubscribe();

    expect(asked).toHaveBeenCalledTimes(1);
  });

  it("is asked again when the medium was kept", async () => {
    outcome = "kept";
    const { client, asked, unsubscribe } = await mountedSheet();

    const deleting = library.deleteLibraryItems?.([{ title: "Voyage", ref: MEDIUM }]);
    answers.shift()?.release();
    await deleting;
    // What stayed is read again — by the deletion's own invalidation, and by the event's.
    await client.invalidateQueries({ queryKey: ["/api/v1/media"] });
    unsubscribe();

    expect(asked.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});

// WHERE THE HOLD LETS GO. A hold that is never released leaves the files of a medium that STAYED
// unread for the whole session, silently, so each way out of a deletion ends the same way: the
// read of a kept medium is asked again — by an invalidation, and with no hold left on its key.
describe("the files read of a medium the deletion left", () => {
  const KEPT = { provider: "tmdb", providerId: "900" } as const;
  const verdict = (ref: { provider: string; providerId: string }, outcome: string) => ({
    ref,
    outcome,
    reason: null,
    owedUntil: null,
  });

  /** One sheet per medium on one cache, each with its own spy on what it asks. */
  async function sheets(refs: { provider: string; providerId: string }[]) {
    const client = new QueryClient();
    library.installLibraryDelete(client);
    const reads = refs.map((ref) => {
      releaseFilesRead(mediaFilesQuery(ref as never).queryKey);
      const asked = vi.fn(async () => ({ videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 0 }));
      const observer = new QueryObserver(client, { ...mediaFilesObserved(ref as never, true), queryFn: asked });
      return { ref, asked, unsubscribe: observer.subscribe(() => undefined) };
    });
    await vi.waitFor(() => expect(reads.every((read) => read.asked.mock.calls.length === 1)).toBe(true));
    return { client, reads };
  }

  /** Whether an invalidation of every media read asks this read again. */
  async function asksAgain(client: QueryClient, read: { asked: ReturnType<typeof vi.fn> }) {
    const before = read.asked.mock.calls.length;
    await client.invalidateQueries({ queryKey: ["/api/v1/media"] });
    return read.asked.mock.calls.length > before;
  }

  it("is asked again after a refusal", async () => {
    const { client, reads } = await sheets([MEDIUM]);

    const deleting = library.deleteLibraryItems?.([{ title: "Voyage", ref: MEDIUM }]);
    answers.shift()?.refuse();
    await deleting;

    expect(releaseFilesRead(mediaFilesQuery(MEDIUM as never).queryKey)).toBe(false);
    expect(await asksAgain(client, reads[0])).toBe(true);
    reads[0].unsubscribe();
  });

  it("is asked again when the request was held back", async () => {
    const { client, reads } = await sheets([MEDIUM]);

    const deleting = library.deleteLibraryItems?.([{ title: "Voyage", ref: MEDIUM }]);
    answers.shift()?.held();
    await deleting;

    expect(releaseFilesRead(mediaFilesQuery(MEDIUM as never).queryKey)).toBe(false);
    expect(await asksAgain(client, reads[0])).toBe(true);
    reads[0].unsubscribe();
  });

  it("is asked again for the medium a partly kept deletion left, and not for the one that went", async () => {
    const { client, reads } = await sheets([MEDIUM, KEPT]);

    const deleting = library.deleteLibraryItems?.([
      { title: "Voyage", ref: MEDIUM },
      { title: "Rester", ref: KEPT },
    ]);
    answers.shift()?.answer([verdict(MEDIUM, "deleted"), verdict(KEPT, "kept")]);
    await deleting;

    expect(releaseFilesRead(mediaFilesQuery(KEPT as never).queryKey)).toBe(false);
    expect(await asksAgain(client, reads[1])).toBe(true);
    expect(await asksAgain(client, reads[0])).toBe(false);
    for (const read of reads) read.unsubscribe();
  });

  it("is asked again by a sheet opened afresh on its address", async () => {
    const client = new QueryClient();
    const asked = vi.fn(async () => ({ videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 0 }));
    // A deletion of the medium took a hold; the medium came back (or the answer never did).
    const { holdFilesRead } = await import("../../lib/media-files");
    holdFilesRead(mediaFilesQuery(MEDIUM as never).queryKey);

    const Sheet = () => {
      useMediaFiles(MEDIUM.provider, MEDIUM.providerId, true);
      return null;
    };
    renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Sheet)));

    expect(releaseFilesRead(mediaFilesQuery(MEDIUM as never).queryKey)).toBe(false);
    const observer = new QueryObserver(client, { ...mediaFilesObserved(MEDIUM as never, true), queryFn: asked });
    const unsubscribe = observer.subscribe(() => undefined);
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
    unsubscribe();
  });
});
