// Dev audit 2 (E6), still there after the first fix (proof pass 2026-12-22): the server's own
// `LibraryItemsDeleted` event invalidates every media read (`features/media/live.ts`), and the
// open sheet — still mounted while the deletion answers — asked `/files` of a folder that was
// gone: a 404 `media.not_found` in the console of a healthy deletion. A files read of a medium
// being deleted is not asked again, whichever path asks, and in whichever order the event and
// the answer arrive.
import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryObserver } from "@tanstack/react-query";

const answers: { release: () => void }[] = [];
let outcome = "deleted";

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  isRequestFailure: () => false,
  read: async () => undefined,
  send: () =>
    new Promise((resolve) => {
      answers.push({
        release: () => resolve({ media: [{ ref: { provider: "tmdb", providerId: "775" }, outcome, reason: null, owedUntil: null }] }),
      });
    }),
}));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: () => undefined } }));

// The namespace, not a destructuring: `deleteLibraryItems` is a live binding filled at install.
const library = await import("./queries");
const { mediaFilesObserved, mediaFilesQuery, releaseFilesRead } = await import("../../lib/media-files");

const MEDIUM = { provider: "tmdb", providerId: "775" } as const;

/** A sheet mounted on the film's files read, as `useMediaFiles` observes it. */
async function mountedSheet() {
  const client = new QueryClient();
  library.installLibraryDelete(client);
  const asked = vi.fn(async () => ({ videos: [], sideFiles: 0, sideBytes: 0, unread: 0 }));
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
