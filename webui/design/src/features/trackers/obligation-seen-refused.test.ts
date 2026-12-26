// « Vu » on a broken obligation says the server's refusal (row 666).
//
// WHAT MAKES THIS NON-VACUOUS. The registered verb is run as a tap on the row's button would, over a write that
// the server refuses, and the toast is read: the row stayed unseen and nothing was said.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const held = vi.hoisted(() => ({
  answer: undefined as unknown,
  refusal: undefined as unknown,
  sent: [] as string[],
  verbs: new Map<string, (value: string) => void>(),
}));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (_method: string, address: string) => {
    held.sent.push(address);
    if (held.refusal !== undefined) throw held.refusal;
    return held.answer;
  },
}));

vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, act: (value: string) => void) => void held.verbs.set(name, act),
}));

import { fillToastDoor } from "../../lib/shell-doors";
import "./verbs";

await i18next.changeLanguage("fr");

const said: string[] = [];
// THE OUTCOMES: the standing sentence saying the act is in progress is read by `lib/act-taken.test.ts`.
fillToastDoor({
  show: (toast: { message: string; standing?: boolean }) => void (toast.standing || said.push(toast.message)),
} as never);

beforeEach(() => {
  held.sent.length = 0;
  held.refusal = undefined;
  held.answer = undefined;
  said.length = 0;
});

describe("« Vu » on a broken obligation", () => {
  it("says the write is held when the outbox keeps it, never that it is seen (row 850)", async () => {
    const { HELD } = await import("../../lib/query-client");
    held.answer = HELD;

    held.verbs.get("obligation-seen")!("c411:abcdef");
    await new Promise((done) => setTimeout(done, 0));

    // french-ok: the rendered toast
    expect(said).toEqual(["Hors connexion : l'action est gardée et partira au retour du réseau."]);
  });

  it("says the refusal by its code when the server refuses the write", async () => {
    held.refusal = { status: 403, title: "refused", detail: "refused", code: "instance.read_only" };

    held.verbs.get("obligation-seen")!("c411:abcdef");
    await new Promise((done) => setTimeout(done, 0));

    expect(held.sent).toEqual(["/api/v1/trackers/c411/broken-obligations/abcdef/seen"]);
    expect(said).toEqual([i18next.t("refusals.instance.read_only")]);
  });
});
