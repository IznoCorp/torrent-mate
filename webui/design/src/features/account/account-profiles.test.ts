// An account's panel offers the shared Plex profiles to an Admin, each to give or take back, and says in one
// sentence what that does; a manager who is not Admin is shown nothing of it (the operator, 2027-01-02).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { accountQuery, accountsQuery } from "../../lib/account";
import { producerFor, type Action, type PanelDescriptor } from "../../ui/panel/contract";

vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: () => undefined }, dialog: undefined,
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
}));

const ADMIN = { id: "admin", kind: "admin", rights: [] };
const MANAGER = { id: "manager", kind: "ordinary", rights: ["accounts.manage"] };
const MEMBER = {
  id: "m1", name: "Member", email: "member@example.test", role: MANAGER, signInKind: "plex", signInAllowed: true,
  sharedProfiles: [4],
};
const viewer = { id: "a1", name: "Viewer", email: "v@example.test", signInKind: "owner", forbiddenWrites: [] };

/** The account's panel, as a viewer of one role is given it. */
function panelOf(role: typeof ADMIN): PanelDescriptor {
  const cache = {
    held: <Data,>(key: readonly unknown[]): Data | undefined => (key[0] === accountsQuery.queryKey[0]
      ? { accounts: [MEMBER], roles: [MANAGER], plexProfiles: [{ id: 4, name: "Duo" }, { id: 5, name: "Other" }] }
      : key[0] === accountQuery.queryKey[0] ? { ...viewer, role } : undefined) as Data | undefined,
  };
  return producerFor("roster")!("m1", cache as never) as PanelDescriptor;
}

/** The profile acts and the notes a panel holds. */
function read(panel: PanelDescriptor): { acts: Action[]; notes: string[] } {
  const blocks = panel.blocs as ({ type: string; text?: string; actions?: Action[] } | null)[];
  return {
    acts: blocks.flatMap((block) => block?.actions ?? []).filter((act) => act.target?.["account-profile"] !== undefined),
    notes: blocks.filter((block) => block?.type === "note").map((block) => block!.text!),
  };
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  await import("./roster-panels");
});

describe("the shared Plex profiles on an account's panel", () => {
  it("are offered to an Admin, the one given to take back, the other to give", () => {
    const { acts, notes } = read(panelOf(ADMIN));
    expect(notes).toContain(i18next.t("screens.accounts.sharedProfiles.what"));
    expect(acts.map((act) => [act.text, act.target?.["account-profile"]])).toEqual([
      [i18next.t("screens.accounts.sharedProfiles.withdraw", { name: "Duo" }), "m1|4|false"],
      [i18next.t("screens.accounts.sharedProfiles.grant", { name: "Other" }), "m1|5|true"],
    ]);
  });

  it("are not drawn for a manager who is not Admin", () => {
    const { acts, notes } = read(panelOf(MANAGER as typeof ADMIN));
    expect(acts).toEqual([]);
    expect(notes).not.toContain(i18next.t("screens.accounts.sharedProfiles.what"));
  });
});
