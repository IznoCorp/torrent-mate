// A change of « Comptes » says at the tap that it is being saved, and nothing else leaves while it is out.
//
// WHAT MAKES THIS NON-VACUOUS. The installed verbs are run as a tap runs them over a write the test holds open,
// and the panels are PRODUCED while it is out. A role's rights are sent as the WHOLE list the change leaves:
// two rights tapped one after the other each left with the list read before the first had landed, so the
// second write undid the first — and nothing on the panel said a write was out.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import { forgetGestures } from "../../lib/one-gesture";

const net = vi.hoisted(() => ({
  waiting: undefined as unknown,
  sent: [] as { address: string; body: unknown }[],
  open: [] as { resolve: (answer: unknown) => void; reject: (failure: unknown) => void }[],
  verbs: new Map<string, (value: string) => void>(),
  turns: new Map<string, ((value: string) => string) | undefined>(),
  toasts: [] as string[],
  redrawn: 0,
  closed: 0,
  dialogs: [] as { heading: string; actions: { text: string; run?: () => void }[] }[],
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => net.toasts.push(message) },
  dialog: { open: (descriptor: never) => void net.dialogs.push(descriptor), close: () => undefined },
  panel: { close: () => { net.closed += 1; }, redraw: () => { net.redrawn += 1; }, produce: () => undefined },
}));
vi.mock("../../lib/verbs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/verbs")>()),
  registerVerb: (name: string, run: (value: string) => void, turns?: (value: string) => string) => {
    net.verbs.set(name, run);
    net.turns.set(name, turns);
  },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  heldBody: async () => net.waiting,
  send: (_method: string, address: string, body: unknown) => {
    net.sent.push({ address, body });
    return new Promise((resolve, reject) => { net.open.push({ resolve, reject }); });
  },
}));

const { installRosterVerbs, PART } = await import("./roster-panels");
const { producerFor } = await import("../../ui/panel/contract");
const { accountQuery, accountsQuery } = await import("../../lib/account");
const { fly, forgetFlights } = await import("../../lib/acts-in-flight");
const { ROSTER_CHANGE } = await import("./roster-change");

const ADMIN = { id: "admin", name: "Admin", kind: "admin", rights: [], bypassesRights: true };
const FRIENDS = { id: "friends", name: "Friends", rights: ["library.read"] };
const GUESTS = { id: "guests", name: "Guests", rights: [] };
const OWNER = { id: "1", name: "Owner", email: "owner@example.org", role: ADMIN, signInKind: "owner", signInAllowed: true, language: "fr" };
const GUEST = { id: "7", name: "Guest", email: "guest@example.org", role: GUESTS, signInKind: "local", signInAllowed: true };
const ROSTER = { accounts: [OWNER, GUEST], roles: [ADMIN, FRIENDS, GUESTS] };

type Button = { text: string; mention?: string; desactive?: boolean; target?: Record<string, string> };

/** The action buttons of one panel, as it is produced now. */
function buttons(kind: "roster" | "role", id: string): Button[] {
  const held = (key: readonly unknown[]) => (key[0] === accountsQuery.queryKey[0] ? ROSTER : OWNER);
  const panel = producerFor(kind)!(id, { held } as never)!;
  const blocks = panel.blocs as ({ type: string; actions?: (Button | null)[] } | null)[];
  return blocks.filter((block) => block?.type === "actions").flatMap((block) => block!.actions as Button[]);
}

/** Lets every promise chained so far run. */
const settled = async () => { for (let turn = 0; turn < 10; turn += 1) await Promise.resolve(); };

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  net.sent.length = 0;
  net.open.length = 0;
  net.toasts.length = 0;
  net.redrawn = 0;
  net.dialogs.length = 0;
  forgetFlights();
  const client = new QueryClient();
  client.setQueryData(accountsQuery.queryKey, ROSTER);
  client.setQueryData(accountQuery.queryKey, OWNER);
  vi.spyOn(client, "refetchQueries").mockResolvedValue();
  vi.spyOn(client, "invalidateQueries").mockResolvedValue();
  installRosterVerbs(client);
});

describe("a right given to a role", () => {
  it("holds the whole role for the gesture: the rights change places once it is given", async () => {
    const turned = (role: string, right: string, on: string) => net.turns.get("role-right")?.([role, right, on].join(PART));
    expect(turned("friends", "library.read", "false")).toBeTruthy();
    expect(turned("friends", "library.delete", "true")).toBe(turned("friends", "library.read", "false"));
    expect(turned("guests", "library.read", "true")).not.toBe(turned("friends", "library.read", "false"));
    expect(net.verbs.get("role-right")!(["friends", "library.read", "false"].join(PART))).toBeInstanceOf(Promise);
  });
});

describe("a role given to an account, while its write is out", () => {
  it("says it is being saved on the role tapped, turns every role off, and sends once", async () => {
    const target = ["7", "friends"].join(PART);
    net.verbs.get("account-role")!(target);
    net.verbs.get("account-role")!(["7", "admin"].join(PART));

    expect(net.sent).toHaveLength(1);
    expect(net.redrawn).toBeGreaterThan(0);
    const busy = buttons("roster", "7");
    expect(i18next.exists("screens.accounts.saving")).toBe(true);
    expect(busy.every((one) => one.desactive === true)).toBe(true);
    expect(busy.find((one) => one.target?.["account-role"] === target)!.mention).toBe(i18next.t("screens.accounts.saving"));

    net.open[0].resolve(undefined);
    await settled();
    expect(net.toasts).toEqual([i18next.t("screens.accounts.saved")]);
    expect(buttons("roster", "7").some((one) => one.desactive !== true)).toBe(true);
  });

  it("is given back, the refusal said, when the server refuses", async () => {
    net.verbs.get("account-role")!(["7", "friends"].join(PART));
    net.open[0].reject({ status: 403, body: { code: "role.escalation" } });
    await settled();

    expect(net.toasts).toHaveLength(1);
    expect(buttons("roster", "7").some((one) => one.desactive !== true)).toBe(true);
  });
});

// Dev, 2026-12-26: one tap in the list of roles made an account Admin.
describe("the Admin role given to an account", () => {
  it("asks first, naming the account, and is sent once confirmed", async () => {
    net.verbs.get("account-role")!(["7", "admin"].join(PART));

    expect(net.sent).toEqual([]);
    expect(net.dialogs).toHaveLength(1);
    expect(net.dialogs[0].heading).toContain("Guest");

    net.dialogs[0].actions.find((action) => action.run !== undefined)!.run!();
    expect(net.sent).toHaveLength(1);
    expect(net.sent[0].address).toBe("/api/v1/accounts/7");
  });
});

// Dev, 2026-12-26: a role was given while the account's password was being sent.
describe("the roles, while a password of the account is being sent", () => {
  it("are all held, and given back at the answer", async () => {
    let answer: (value?: unknown) => void = () => undefined;
    const sending = fly(ROSTER_CHANGE, "account-password:7", () => new Promise((resolve) => { answer = resolve; }));
    expect(buttons("roster", "7").every((one) => one.desactive === true)).toBe(true);
    answer();
    await sending;
    expect(buttons("roster", "7").some((one) => one.desactive !== true)).toBe(true);
  });
});

// Dev, 2026-12-26: a server that broke and a network that was cut both read as a right refused.
describe("why a role was not given", () => {
  const refused = i18next.t.bind(i18next);
  const said = async (failure: unknown) => {
    net.verbs.get("account-role")!(["7", "friends"].join(PART));
    net.open[0].reject(failure);
    await settled();
    return net.toasts[0];
  };

  it("is the server's fault when the server broke", async () => {
    const words = await said({ status: 500, title: "x", detail: "" });
    expect(words).not.toBe(refused("screens.accounts.refused"));
    expect(words).toBe(refused("refusals.internal"));
  });

  it("is the network's when nothing answered, and the right's when it was refused", async () => {
    expect(await said(new TypeError("Failed to fetch"))).not.toBe(refused("screens.accounts.refused"));
    net.toasts.length = 0;
    net.open.length = 0;
    // A MOMENT LATER: a tap just after the answer belongs to the gesture before it.
    forgetGestures();
    expect(await said({ status: 403, title: "x", detail: "" })).toBe(refused("screens.accounts.refused"));
  });
});

// Dev, 2026-12-26: `?panel=roster:…` typed or reloaded opened nothing.
describe("the panels' addresses", () => {
  it("reopen the account or the role the roster holds, and no other", async () => {
    const { holderFor } = await import("../../ui/panel/contract");
    const cache = { held: () => ROSTER } as never;
    expect(holderFor("roster")!("7", cache)).toBe(true);
    expect(holderFor("role")!("guests", cache)).toBe(true);
    expect(holderFor("roster")!("guests", cache)).toBe(false);
    expect(holderFor("role")!("7", cache)).toBe(false);
  });
});

describe("two rights of a role tapped one after the other", () => {
  it("send one list: the second waits for the first, and cannot leave with the list read before it", async () => {
    net.verbs.get("role-right")!(["friends", "media.request", "true"].join(PART));
    net.verbs.get("role-right")!(["friends", "library.delete", "true"].join(PART));
    await settled();

    expect(net.sent).toEqual([{ address: "/api/v1/roles/friends", body: { rights: ["library.read", "media.request"] } }]);
    expect(buttons("role", "friends").every((one) => one.desactive === true)).toBe(true);
  });
});

describe("a right changed while another one's write waits for the network", () => {
  it("sends both: the list is made over the one that waits, not over the one the server served", async () => {
    net.waiting = { rights: ["library.read", "media.request"] };
    net.verbs.get("role-right")!(["friends", "library.delete", "true"].join(PART));
    await settled();
    net.waiting = undefined;

    expect(net.sent.map((one) => one.body)).toEqual([{ rights: ["library.read", "media.request", "library.delete"] }]);
  });
});

describe("a role deleted, while its write is out", () => {
  it("sends once, and closes its panel with the done word when the answer lands", async () => {
    // TAPPED IN AN OPEN PANEL, as the panel host counts it: the one the answer closes.
    (await import("../../lib/panel-opening")).panelOpened();
    net.verbs.get("confirm-role-delete")!("friends");
    net.verbs.get("confirm-role-delete")!("friends");

    expect(net.sent).toHaveLength(1);
    expect(buttons("role", "friends").every((one) => one.desactive === true)).toBe(true);

    net.open[0].resolve(undefined);
    await settled();
    expect(net.closed).toBeGreaterThan(0);
    expect(net.toasts).toEqual([i18next.t("screens.accounts.roleDelete.done")]);
  });
});

describe("an access given back, while its write is out", () => {
  it("sends once", () => {
    net.verbs.get("account-access")!(["7", "true"].join(PART));
    net.verbs.get("account-access")!(["7", "true"].join(PART));

    expect(net.sent).toHaveLength(1);
  });
});
