// A library deletion that did not go through says what is known of it (product-intent § 8): nothing was deleted when the
// server refused it, else that nobody knows, and to look again. The row is not taken off the screen either way, and the
// library is read again.
//
// WHAT MAKES THIS NON-VACUOUS. The real deletion runs over a layer that throws what each failure throws. « Le réseau n'a
// pas répondu : l'action n'a pas été faite » stood over an answer that was lost, which may have deleted the folders.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import "../../i18n";

const shown = vi.hoisted(() => ({ toasts: [] as string[], failure: undefined as unknown, asked: undefined as unknown }));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (_method: string, _address: string, body: unknown) => {
    shown.asked = body;
    throw shown.failure;
  },
}));

const library = await import("./queries");

/** Asks for a deletion that fails so, and answers what the reads were told. */
async function deletedWith(failure: unknown) {
  const client = new QueryClient();
  const invalidated = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
  shown.failure = failure;
  library.installLibraryDelete(client);
  const answer = await library.deleteLibraryItems?.([{ title: "Voyage", ref: { provider: "tmdb", providerId: "775" } }]);
  expect(answer).toBeNull();
  expect(invalidated).toHaveBeenCalledWith({ queryKey: ["/api/v1/library/items"] });
  return invalidated;
}

const UNKNOWN = () => i18next.t("verbs.library.deleteUnknown");
const NOTHING_WENT = () => i18next.t("verbs.library.deleteNothingWent");

describe("the library's deletion that did not go through", () => {
  beforeEach(async () => {
    shown.toasts.length = 0;
    await i18next.changeLanguage("fr");
  });

  it.each([
    ["no answer from the network", new TypeError("Failed to fetch")],
    ["a proxy's breakdown", { status: 502 }],
    ["the server's own", { status: 500, code: "internal" }],
  ])("says that nobody knows, and reads the sheets again: %s", async (_, failure) => {
    const invalidated = await deletedWith(failure);
    expect(shown.toasts).toEqual([UNKNOWN()]);
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ["/api/v1/media"] });
  });

  it.each([
    ["a run in progress", { status: 409, code: "library.locked" }],
    ["a library that cannot be read", { status: 503, code: "library.unavailable" }],
  ])("says why, then that nothing was deleted: %s", async (_, failure) => {
    await deletedWith(failure);
    expect(shown.toasts).toEqual([`${i18next.t(`refusals.${failure.code}`)} ${NOTHING_WENT()}`]);
  });

  it("asks for each medium on what its folders held when they were shown", async () => {
    shown.failure = { status: 409, code: "library.folders_changed" };
    library.installLibraryDelete(new QueryClient());
    const ref = { provider: "tmdb", providerId: "775" } as const;
    await library.deleteLibraryItems?.([{ title: "Voyage", ref, folders: 2, state: "a1b2" }, { title: "Lune", ref }]);
    expect(shown.asked).toEqual({ media: [{ ...ref, folders: 2, state: "a1b2" }, ref] });
  });

  it("does not say it twice where the refusal's words do", async () => {
    await deletedWith({ status: 409, code: "library.folders_changed" });
    await deletedWith({ status: 409, code: "media.ambiguous" });
    await deletedWith({ status: 403 });
    expect(shown.toasts).toEqual([
      i18next.t("refusals.library.folders_changed"), i18next.t("refusals.media.ambiguous"), i18next.t("verbs.library.deleteRefused"),
    ]);
  });
});
