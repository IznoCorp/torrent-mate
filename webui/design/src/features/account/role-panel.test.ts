// A role's panel: it says which rights the role holds, and offers a right's switch only where the server takes it.
//
// WHAT MAKES THIS NON-VACUOUS. The server judges a change on the role's WHOLE new list (`check_may_give_rights`),
// the panel judged the one right switched: a manager was offered « Retirer : … » on a role holding a right beyond
// its own, and the server refused it (BUGS.md, old row 651). And the panel said a role's rights only through the
// verb of twenty buttons, the pill beside each speaking of the default roles (preprod reading, 2026-12-26).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { accountQuery, accountsQuery } from "../../lib/account";
import { followsEvents, producerFor, type Action, type PanelDescriptor } from "../../ui/panel/contract";

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: () => undefined }, dialog: undefined,
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
}));

const MANAGER_ROLE = { id: "manager", kind: "ordinary", rights: ["library.read", "acquisition.request", "accounts.manage"] };
const WITHIN = { id: "reader", kind: "ordinary", rights: ["library.read"] };
const BEYOND = { id: "keeper", kind: "ordinary", rights: ["library.read", "library.delete"] };
const manager = {
  id: "a1", name: "Manager", email: "manager@example.test", role: MANAGER_ROLE, signInKind: "password", language: "fr",
  forbiddenWrites: [],
};
const cache = {
  held: <Data,>(key: readonly unknown[]): Data | undefined => (key[0] === accountsQuery.queryKey[0]
    ? { accounts: [], roles: [MANAGER_ROLE, WITHIN, BEYOND] }
    : key[0] === accountQuery.queryKey[0] ? manager : undefined) as Data | undefined,
};

/**
 * One role's panel, as the producer builds it for the manager.
 *
 * @param id The role.
 * @returns The descriptor.
 */
function panelOf(id: string): PanelDescriptor {
  return producerFor("role")!(id, cache as never) as PanelDescriptor;
}

/**
 * The switch of one right on a role's panel.
 *
 * @param id The role.
 * @param right The right.
 * @returns The action whose target names that right.
 */
function switchOf(id: string, right: string): Action {
  return (panelOf(id).blocs as ({ actions?: Action[] } | null)[])
    .flatMap((block) => block?.actions ?? [])
    .find((action) => String(action.target?.["role-right"] ?? "").split("|")[1] === right)!;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  await import("./roster-panels");
});

describe("a right's switch on a role's panel", () => {
  it("is offered where the whole list the change leaves is within the manager's reach", () => {
    expect(switchOf("reader", "acquisition.request").desactive).toBe(false);
    expect(switchOf("reader", "library.read").desactive).toBe(false);
  });

  it("is greyed where the role keeps a right beyond the manager's, as the server refuses the whole list", () => {
    // `library.read` is within reach, and what withdrawing it leaves — `library.delete` — is not.
    expect(switchOf("keeper", "library.read").desactive).toBe(true);
    expect(switchOf("keeper", "acquisition.request").desactive).toBe(true);
  });

  it("is offered to withdraw the one right beyond reach: the list it leaves is within it", () => {
    expect(switchOf("keeper", "library.delete").desactive).toBe(false);
  });

  it("is greyed for a right the manager does not hold", () => {
    expect(switchOf("reader", "library.delete").desactive).toBe(true);
  });
});

describe("what a role's panel says of its rights", () => {
  it("names the rights the role holds, in one sentence", () => {
    const notes = (panelOf("keeper").blocs as ({ type: string; text?: string } | null)[])
      .filter((block) => block?.type === "note").map((block) => block!.text);

    expect(notes).toContain(i18next.t("screens.accounts.roleHolds", {
      count: 2,
      rights: [i18next.t("access.rights.library.read"), i18next.t("access.rights.library.delete")].join(", "),
    }));
  });

  it("says of each right whether THIS role holds it, the rights held first", () => {
    expect(switchOf("keeper", "library.delete").mention).toBe(i18next.t("screens.accounts.rightHeld"));
    expect(switchOf("keeper", "acquisition.request").mention).toBe(i18next.t("screens.accounts.rightNotHeld"));
    const order = (panelOf("keeper").blocs as ({ actions?: Action[] } | null)[])
      .flatMap((block) => block?.actions ?? [])
      .filter((action) => action.target?.["role-right"] !== undefined)
      .map((action) => String(action.target!["role-right"]).split("|")[1]);
    expect(order.slice(0, 2)).toEqual(["library.read", "library.delete"]);
    expect(order).toHaveLength(25);
  });

  it("says a role that holds nothing holds nothing", () => {
    const empty = { id: "empty", kind: "ordinary", rights: [] };
    const held = { held: <Data,>(key: readonly unknown[]): Data | undefined => (key[0] === accountsQuery.queryKey[0]
      ? { accounts: [], roles: [empty] } : manager) as Data | undefined };
    const notes = ((producerFor("role")!("empty", held as never) as PanelDescriptor).blocs as ({ type: string; text?: string } | null)[])
      .filter((block) => block?.type === "note").map((block) => block!.text);

    expect(notes).toContain(i18next.t("screens.accounts.roleHoldsNothing"));
  });
});

// THE HOST DRAWS THEM AGAIN when an event moves the roster (`app/panel-stale-read.test.ts` plays it): opened in a second
// tab, they kept the role before a change until the page was reloaded.
describe("an account's or a role's panel left open", () => {
  it.each(["roster", "role"])("follows the server's events (%s)", (kind) => {
    expect(followsEvents(kind)).toBe(true);
  });
});
