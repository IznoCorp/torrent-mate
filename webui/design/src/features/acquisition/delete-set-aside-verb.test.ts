// A refused « Supprimer » of a folder set aside says so, and throws nothing at the page.
//
// WHAT MAKES THIS NON-VACUOUS. The confirming action is RUN the way the dialog runs it, and the
// layer refuses the deletion with the problem body a refusal really is (a plain object, not an
// `Error`). Before the repair the act threw that object at the page: an unhandled rejection that a
// browser prints as « Object », with no toast and a queue left as it was. Here the refusal must come
// out as the toast's words, the folder must stay in the reads, and no rejection may escape the act.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";

// THE RUNNER'S OWN PROCESS, typed by what is used of it: the app's types carry no Node.
const runner = (globalThis as unknown as {
  process: { on: (event: string, listener: (reason: unknown) => void) => void; off: (event: string, listener: (reason: unknown) => void) => void };
}).process;

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const invalidated: unknown[] = [];
let refusal: unknown = null;
let answer: unknown;
const addressed: string[] = [];

vi.mock("../../lib/query-client", () => ({
  read: async (address: string) => {
    addressed.push(`GET ${address}`);
    return { case: "only_copy" };
  },
  HELD: Symbol.for("test-held"),
  send: async (method: string, address: string) => {
    addressed.push(`${method} ${address}`);
    if (refusal !== null) throw refusal;
    return answer;
  },
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: { invalidateQueries: async (filters: unknown) => void invalidated.push(filters) },
}));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => said.push(message) },
}));
vi.mock("../../lib/verbs", () => ({ registerVerb: () => undefined }));
// THE STAGED MEDIUM ITS CARD SERVES (row 106): the verb is addressed by it, read off the card.
vi.mock("../../lib/queue", () => ({
  stagedMediaIdOf: async (title: string) => `staged-${title}`,
  stagedMediaAddress: (mediaId: string, verb?: string) =>
    `/api/v1/staging/media/${mediaId}${verb === undefined ? "" : `/${verb}`}`,
}));

const { openDeleteConfirm } = await import("./delete-set-aside-verb");

/** Opens the confirmation and runs the action that confirms it, as the dialog's button does. */
async function confirm(title: string): Promise<void> {
  openDeleteConfirm(title);
  await vi.waitFor(() => expect(opened).toHaveLength(1));
  opened[0]?.actions.find((action) => action.tone === "danger")?.run?.();
  // The act is a promise nothing awaits: let it settle, and any rejection it leaves reach the runner.
  await new Promise((settle) => setTimeout(settle, 20));
}

describe("deleting a folder set aside", () => {
  const escaped: unknown[] = [];
  const catchEscaped = (reason: unknown) => void escaped.push(reason);

  beforeEach(() => {
    addressed.length = 0;
    opened.length = 0;
    said.length = 0;
    invalidated.length = 0;
    escaped.length = 0;
    refusal = null;
    answer = undefined;
    runner.on("unhandledRejection", catchEscaped);
  });
  afterEach(() => {
    runner.off("unhandledRejection", catchEscaped);
  });

  it("reads the copies and deletes by the staged medium its card serves, never by its title", async () => {
    answer = { ok: true };
    await confirm("Lucky");
    expect(addressed).toEqual([
      "GET /api/v1/staging/media/staged-Lucky/copies",
      "DELETE /api/v1/staging/media/staged-Lucky",
    ]);
  });

  it("says the folder is deleted when the layer accepts", async () => {
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("verbs.acquisition.deleteStaged.done", { title: "Lucky" })]);
    expect(escaped).toEqual([]);
  });

  it("says the refusal in the interface's words, and lets nothing escape the act", async () => {
    refusal = { status: 403, title: "a right this account does not hold", code: "auth.forbidden" };
    await confirm("Lucky");
    expect(escaped).toEqual([]);
    expect(said).toHaveLength(1);
    expect(said[0]).not.toBe(i18next.t("verbs.acquisition.deleteStaged.done", { title: "Lucky" }));
    expect(said[0]).toBe(i18next.t("verbs.acquisition.deleteStaged.refused", { title: "Lucky" }));
  });

  it("says the deletion is held, never done, when the outbox keeps it", async () => {
    answer = Symbol.for("test-held");
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("verbs.acquisition.deleteStaged.held", { title: "Lucky" })]);
    expect(said[0]).not.toBe(i18next.t("verbs.acquisition.deleteStaged.done", { title: "Lucky" }));
    expect(invalidated).toEqual([]);
    expect(escaped).toEqual([]);
  });

  it("does not word a network error as a refusal", async () => {
    refusal = new TypeError("network down");
    await confirm("Lucky");
    expect(escaped).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.acquisition.deleteStaged.failed", { title: "Lucky" })]);
    expect(said[0]).not.toBe(i18next.t("verbs.acquisition.deleteStaged.refused", { title: "Lucky" }));
  });

  it("says a refusal in the words of its code, not the fallback", async () => {
    refusal = { status: 403, title: "a right this account does not hold", code: "right.missing", params: {} };
    await confirm("Lucky");
    expect(said).toEqual([i18next.t("refusals.right.missing")]);
  });
});
