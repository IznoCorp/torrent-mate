// A library delete confirmed with no answer from the network is not held: it says it was not sent,
// the row is not taken off the screen, and the library is read again, since the request may have
// been delivered (product-intent § 1; the table's `deleteLibraryItems`).
import { describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import "../../i18n";

const shown = vi.hoisted(() => ({ toasts: [] as string[] }));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async () => {
    throw new TypeError("Failed to fetch");
  },
}));

const library = await import("./queries");

describe("the library's deletion with no answer from the network", () => {
  it("says it was not sent, answers nothing held, and reads the library again", async () => {
    const client = new QueryClient();
    const invalidated = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    library.installLibraryDelete(client);

    const answer = await library.deleteLibraryItems?.([{ title: "Voyage", ref: { provider: "tmdb", providerId: "775" } }]);

    expect(answer).toBeNull();
    expect(shown.toasts).toEqual([i18next.t("verbs.acquisition.failed")]);
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ["/api/v1/library/items"] });
  });
});
