// Deleting an account from « Comptes » (§ 17): offered where the server would take it, asked first with what stays
// said, sent once, and what it asked for goes on naming it as a removed account.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";

type Asked = { heading: string; body: { runs: { text: string }[] }[]; actions: { text: string; run?: () => void }[] };

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  dialogs: [] as unknown[],
  verbs: new Map<string, (value: string) => void>(),
  sent: [] as unknown[][],
  answers: [] as (() => void)[],
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
  dialog: { open: (asked: unknown) => void shown.dialogs.push(asked), close: () => undefined },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
}));
vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, run: (value: string) => void) => void shown.verbs.set(name, run),
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: (...args: unknown[]) => {
    shown.sent.push(args);
    return new Promise((resolve) => shown.answers.push(() => resolve({ ok: true })));
  },
}));

const { accountDeletion, deletionOffered, installAccountDeletion } = await import("./account-delete");
const { accountsQuery } = await import("../../lib/account");
const { originLine } = await import("../acquisition/card-markup");

const ADMIN = { id: "admin", kind: "admin", rights: [] } as unknown as Schemas["Role"];
const GUEST = { id: "local-guest", kind: "ordinary", rights: ["accounts.manage"] } as unknown as Schemas["Role"];

/** One account of the roster. */
const account = (id: string, signInKind: string, role = GUEST) =>
  ({ id, name: id, email: `${id}@example.org`, role, signInKind, signInAllowed: true }) as Schemas["AccountSummary"];
/** The signed-in account. */
const manager = (role: Schemas["Role"]) =>
  ({ id: "me", name: "me", role, signInKind: "local", forbiddenWrites: [] }) as unknown as Schemas["Account"];

describe("where the deletion is offered", () => {
  it("is an Admin's, on any account but the server's owner and its own", () => {
    expect(deletionOffered(account("lea", "local"), manager(ADMIN))).toBe(true);
    expect(deletionOffered(account("lea", "plex", ADMIN), manager(ADMIN))).toBe(true);
    expect(deletionOffered(account("lea", "local"), manager(GUEST))).toBe(false);
    expect(deletionOffered(account("owner", "owner", ADMIN), manager(ADMIN))).toBe(false);
    expect(deletionOffered(account("me", "local", ADMIN), manager(ADMIN))).toBe(false);
    expect(deletionOffered(account("lea", "local"), undefined)).toBe(false);
  });

  it("says it is running while it is out, and waits for any other change", () => {
    const act = (flight?: string) =>
      (accountDeletion(account("lea", "local"), manager(ADMIN), flight) as unknown as { actions: { text: string; desactive: boolean }[] }).actions[0];
    expect([act().text, act().desactive]).toEqual([i18next.t("screens.accounts.accountDelete.act"), false]);
    expect([act("account-delete:lea").text, act("account-delete:lea").desactive])
      .toEqual([i18next.t("screens.accounts.accountDelete.deleting"), true]);
    expect(act("account-role:x").desactive).toBe(true);
  });
});

describe("the deletion itself", () => {
  let client: QueryClient;
  beforeEach(() => {
    for (const list of [shown.toasts, shown.dialogs, shown.sent, shown.answers]) list.length = 0;
    client = new QueryClient();
    vi.spyOn(client, "refetchQueries").mockResolvedValue();
    client.setQueryData(accountsQuery.queryKey, { accounts: [account("lea", "local"), account("tom", "plex")], roles: [] });
    installAccountDeletion(client);
  });

  /** The words of the question asked last. */
  const words = () => (shown.dialogs.at(-1) as Asked).body.map((one) => one.runs[0].text);

  it("asks first, saying what stays, and that a Plex person comes back with a new account", () => {
    shown.verbs.get("account-delete")!("lea");
    expect((shown.dialogs[0] as Asked).heading).toBe(i18next.t("screens.accounts.accountDelete.heading", { name: "lea" }));
    expect(words()).toEqual([i18next.t("screens.accounts.accountDelete.body"), i18next.t("screens.accounts.accountDelete.kept")]);
    shown.verbs.get("account-delete")!("tom");
    expect(words()).toContain(i18next.t("screens.accounts.accountDelete.plex"));
    expect(shown.sent).toEqual([]);
  });

  it("is sent once however often it is confirmed, and says its outcome", async () => {
    shown.verbs.get("account-delete")!("lea");
    const confirm = (shown.dialogs[0] as Asked).actions[0].run!;
    confirm();
    confirm();
    expect(shown.sent).toEqual([["DELETE", "/api/v1/accounts/lea"]]);
    shown.answers[0]();
    await vi.waitFor(() => expect(shown.toasts).toEqual([i18next.t("screens.accounts.accountDelete.done", { name: "lea" })]));
  });
});

describe("what a deleted account asked for", () => {
  it("names it as it was, said to be removed", () => {
    const line = originLine({
      requesters: [{ id: "a", name: "Lena", via: "follow", removed: true }, { id: "b", name: "Noah", via: "follow" }],
    } as unknown as Parameters<typeof originLine>[0]);
    expect(line).toContain(i18next.t("surfaces.card.requester.removedAccount", { name: "Lena" }));
    expect(line).toContain("Noah");
    expect(line).not.toContain(i18next.t("surfaces.card.requester.removedAccount", { name: "Noah" }));
  });
});
