// Dev audit 2 (E6): a deletion that succeeded left the open sheet asking `/files` of a medium
// that was gone — a 404 `media.not_found` in the console of a healthy deletion. The invalidation
// of the media reads refetched the files read the still-mounted sheet holds; the files read of
// what went is dropped from the cache instead.
import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryObserver } from "@tanstack/react-query";

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol("held"),
  isRequestFailure: () => false,
  read: async () => undefined,
  send: async () => ({ media: [{ ref: { provider: "tmdb", providerId: "775" }, outcome: "deleted", reason: null, owedUntil: null, foldersOfAnotherMedium: [] }] }),
}));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: () => undefined } }));

// The namespace, not a destructuring: `deleteLibraryItems` is a live binding filled at install.
const library = await import("./queries");
const { mediaFilesQuery } = await import("../../lib/media-files");

describe("the sheet still open when its medium is deleted", () => {
  it("does not ask the server for the files of what just went", async () => {
    const client = new QueryClient();
    library.installLibraryDelete(client);
    const asked = vi.fn(async () => ({ videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 0 }));
    const files = { ...mediaFilesQuery({ provider: "tmdb", providerId: "775" }), queryFn: asked };
    // The sheet is mounted: its files read has an observer, as `useMediaFiles` gives it.
    const observer = new QueryObserver(client, files);
    const unsubscribe = observer.subscribe(() => undefined);
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));

    await library.deleteLibraryItems?.([{ title: "Voyage", ref: { provider: "tmdb", providerId: "775" } }]);
    await new Promise((resolve) => setTimeout(resolve, 20));
    unsubscribe();

    expect(asked).toHaveBeenCalledTimes(1);
  });
});
