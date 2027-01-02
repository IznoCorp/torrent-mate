// « Comptes »' two panels and their acts — an account and its ONE role, a role
// and its rights (§ 17; ruling 20; round 9 Q14 = A).
//
// ESCALATION IS DRAWN AS WELL AS REFUSED: a manager who is not Admin sees the
// roles and rights its own role does not include GREYED, never offered as an
// act the server would refuse (round 9 Q14: « greyed on screen, refused by the
// guard if forced »). What is within reach is the model's answer on the
// manager's own role — never a role compared by name.
//
// A CHANGE REACHES THE ACCOUNT IT CONCERNS through the answer (demand M, F37):
// the roster and the signed-in account are read again, and every surface that
// draws by rights recomposes from what comes back — no poll.
//
// ONLY THE SERVER'S OWNER GIVES THE ADMIN ROLE (the operator, 2026-10-04: « seul
// le compte propriétaire peut promouvoir Admin ; un autre Admin ne le peut pas »):
// to another Admin the Admin choice is GREYED WITH ITS REASON, as an escalation is
// — never an act the server would refuse; and THE OWNER'S ACCOUNT NEVER LEAVES
// ADMIN, so on its panel every other role is greyed with that reason, to the
// owner itself too. AN ADMIN NEVER RESETS ITS OWN PASSWORD
// here (the operator, 2026-10-04): its panel says it changes in Profil.
//
// A ROLE IS DELETED ONLY WHEN NOTHING DEPENDS ON IT (the operator, 2026-10-04:
// « seulement s'il est attribué à aucun compte »; ruling A: nor when a newcomer
// starts on it), and Delete is OFFERED only there — never an act the server
// would refuse. It asks first (NE-DOIT-PAS-6).
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { IN_FLIGHT, flightOf, fly } from "../../lib/acts-in-flight";

import { accountQuery, accountsQuery, roleLabel } from "../../lib/account";
import { RIGHTS, bypassesRights, rightsOf, sameRole, type Right } from "../../lib/rights";
import { sayInTurn } from "../../lib/asked-outcomes";
import { HELD, heldBody, onReplayed, send } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { neverHeldWords } from "../../lib/unsent-words";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { dialog, panel, screens, toast } from "../../lib/shell-doors";
import { registerVerb } from "../../lib/verbs";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import type { Schemas } from "../../lib/contract-schemas";
import { accountDeletion, installAccountDeletion } from "./account-delete";
import { typedRoleName } from "./panel-role-name";
import { ROSTER_CHANGE } from "./roster-change";

type Roster = Schemas["Roster"];
type Role = Schemas["Role"];

// What separates the parts a verb carries: an id never carries it.
export const PART = "|";

/** The addresses the roster is changed at. */
const ROSTER_WRITE = /^\/api\/v1\/(accounts|roles)(\/|$)/;

/**
 * Whether the signed-in manager may hand out a set of rights: Admin any, any
 * other manager only rights its own role holds (round 9 Q14 = A).
 *
 * @param rights The rights handed out.
 * @param account The manager, as `readAccount` answered it.
 * @returns True when every right is within the manager's reach.
 */
export function withinReach(rights: readonly Right[], account: Schemas["Account"] | undefined): boolean {
  if (account === undefined) return false;
  const own = rightsOf({ ...account, forbiddenWrites: [] });
  return rights.every((right) => own.holds(right));
}

/**
 * The variant one change flies under: its verb and what it carries.
 *
 * @param verb The verb tapped.
 * @param value What its control carried.
 * @returns The variant, which the panel compares its own buttons to.
 */
function variantOf(verb: string, value: string): string {
  return `${verb}:${value}`;
}

/**
 * The rights a role holds once one of them is switched: what `updateRole` is sent, and judges whole.
 *
 * @param current The rights the role holds.
 * @param right The right switched.
 * @param on Whether it is given (true) or withdrawn.
 * @returns The list the change leaves.
 */
export function rightsAfter(current: readonly Right[], right: Right, on: boolean): Right[] {
  return on ? [...current.filter((one) => one !== right), right] : current.filter((one) => one !== right);
}

/**
 * How many rights a role carries, in words — Admin's holds no list, it
 * bypasses every right (ruling 22), and « 0 droit » would say the opposite.
 */
function said(role: Role): string {
  if (bypassesRights(role)) return i18next.t("screens.accounts.bypass");
  return i18next.t("screens.accounts.roleCount", { count: role.rights.length });
}

/**
 * One account's panel: its role, and the roles it may be given.
 *
 * @param id The account.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the roster has not landed.
 */
function accountPanel(id: string, cache: PanelCache): PanelDescriptor | null {
  const roster = cache.held<Roster>(accountsQuery.queryKey);
  const manager = cache.held<Schemas["Account"]>(accountQuery.queryKey);
  const account = roster?.accounts.find((one) => one.id === id);
  if (roster === undefined || account === undefined) return null;
  const translate = i18next.t.bind(i18next);
  const own = manager !== undefined && manager.id === account.id && !bypassesRights(manager.role);
  const demotedFrom = roster.roles.find((one) => one.id === account.demotedFrom);
  const admin = manager !== undefined && bypassesRights(manager.role);
  const self = manager !== undefined && manager.id === account.id;
  // AN ADMIN WHO IS NOT THE OWNER may keep an Admin on Admin, never put one there.
  const ownerOnly = admin && manager.signInKind !== "owner" && !bypassesRights(account.role);
  // THE OWNER'S ACCOUNT NEVER LEAVES ADMIN, whoever looks at it — the owner too.
  const ownerStays = account.signInKind === "owner";
  // A CHANGE IS OUT: the role tapped says « Enregistrement… », and every role waits for its answer.
  const flight = flightOf(ROSTER_CHANGE);
  // THE SHARED PLEX PROFILES ARE ANSWERED TO AN ADMIN ALONE (the operator, 2027-01-02): two people watch on one
  // profile, and what is watched there counts for each account it is given to.
  const profiles = admin ? roster.plexProfiles ?? [] : [];
  return {
    address: "roster:" + id,
    title: account.name,
    meta: [{ m: account.email }],
    puce: ["info", roleLabel(account.role)],
    blocs: [
      { type: "note", text: translate(`screens.accounts.signInKind.${account.signInKind}`) },
      demotedFrom ? { type: "note", text: translate("screens.accounts.demoted", { role: roleLabel(demotedFrom) }) } : null,
      // ITS PASSWORD, by its kind (the operator, 2026-10-03): a local account's
      // provisional one is set again here; the owner's fallback one only on the
      // server — said in the words its refusal already has.
      // ADMIN ONLY (the operator, 2026-10-03): another manager is shown nothing of it (product-intent § 17).
      account.signInKind === "local" && admin && !self
        ? { type: "accountPassword", account: account.id, name: account.name } : null,
      account.signInKind === "local" && admin && self ? { type: "note", text: translate("screens.accounts.reset.own") } : null,
      account.signInKind === "owner" ? { type: "note", text: translate("refusals.password.held_by_cli") } : null,
      { type: "note", text: translate("screens.accounts.oneRole") },
      own ? { type: "note", text: translate("screens.accounts.notOwnRole") } : null,
      ownerOnly ? { type: "note", text: translate("screens.accounts.adminOwnerOnly") } : null,
      ownerStays ? { type: "note", text: translate("screens.accounts.ownerStaysAdmin") } : null,
      {
        type: "actions",
        actions: roster.roles.map((role) => ({
          text: roleLabel(role),
          mention: flight === variantOf("account-role", [account.id, role.id].join(PART)) ? translate("screens.accounts.saving")
            : sameRole(role, account.role) ? translate("screens.accounts.current")
            : ownerOnly && bypassesRights(role) ? translate("screens.accounts.ownerOnly")
            : ownerStays && !bypassesRights(role) ? translate("screens.accounts.ownerStays") : said(role),
          // GREYED, NEVER HIDDEN, where the manager may not give it: the
          // escalation is drawn so it is not a surprise (round 9 Q14 = A).
          desactive: flight !== undefined || own || sameRole(role, account.role)
            || (bypassesRights(role) && !(manager !== undefined && bypassesRights(manager.role)))
            || (bypassesRights(role) && ownerOnly)
            || (ownerStays && !bypassesRights(role))
            || !withinReach(role.rights, manager),
          target: { "account-role": [account.id, role.id].join(PART) },
        })),
      },
      profiles.length > 0 ? { type: "note", text: translate("screens.accounts.sharedProfiles.what") } : null,
      profiles.length > 0
        ? {
          type: "actions",
          actions: profiles.map((profile) => {
            const given = account.sharedProfiles?.includes(profile.id) ?? false;
            const value = [account.id, profile.id, String(!given)].join(PART);
            return {
              text: translate(given ? "screens.accounts.sharedProfiles.withdraw" : "screens.accounts.sharedProfiles.grant",
                { name: profile.name }),
              mention: translate(flight === variantOf("account-profile", value) ? "screens.accounts.saving"
                : given ? "screens.accounts.sharedProfiles.shared" : "screens.accounts.sharedProfiles.notShared"),
              desactive: flight !== undefined,
              target: { "account-profile": value },
            };
          }),
        }
        : null,
      accountDeletion(account, manager, flight),
    ],
  };
}

/**
 * Whether a role may be deleted by this manager: no account holds it, no
 * newcomer starts on it (ruling A), it is not Admin's, and its rights are
 * within the manager's reach (round 9 Q14 = A).
 *
 * @param role The role.
 * @param roster The roster, its accounts each on its role.
 * @param manager The signed-in manager.
 * @returns True when Delete is offered.
 */
export function deletable(role: Role, roster: Roster, manager: Schemas["Account"] | undefined): boolean {
  if (bypassesRights(role) || (role.defaultFor ?? []).length > 0) return false;
  if (roster.accounts.some((account) => sameRole(account.role, role))) return false;
  return withinReach(role.rights, manager);
}

/**
 * One role's panel: what it is, and each right of § 1.2 it holds or does not.
 *
 * @param id The role.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the roster has not landed.
 */
function rolePanel(id: string, cache: PanelCache): PanelDescriptor | null {
  const roster = cache.held<Roster>(accountsQuery.queryKey);
  const manager = cache.held<Schemas["Account"]>(accountQuery.queryKey);
  const role = roster?.roles.find((one) => one.id === id);
  if (roster === undefined || role === undefined) return null;
  const translate = i18next.t.bind(i18next);
  const say = (right: Right) => translate(`access.rights.${right}`);
  // THE ADMIN ROLE HOLDS NO LIST (ruling 22): it says so and offers nothing.
  if (bypassesRights(role))
    return {
      address: "role:" + id,
      title: roleLabel(role),
      blocs: [{ type: "note", text: translate("screens.accounts.adminRole") }],
    };
  const own = manager !== undefined && sameRole(manager.role, role) && !bypassesRights(manager.role);
  // ITS NAME IS OFFERED where the manager may change the role: not its own,
  // within its reach (round 9 Q14 = A: a manager renames only a role whose
  // rights it holds).
  const nameOffered = !own && withinReach(role.rights, manager);
  // A CHANGE IS OUT: the control tapped says so, and every control of the role waits for its answer.
  const flight = flightOf(ROSTER_CHANGE);
  const busy = flight !== undefined;
  return {
    address: "role:" + id,
    title: roleLabel(role),
    blocs: [
      // WHO STARTS ON IT (O-K1-4): its rights are every such newcomer's.
      ...(role.defaultFor ?? []).map((kind) => ({ type: "note" as const, text: translate(`screens.accounts.defaultFor.${kind}`) })),
      own ? { type: "note", text: translate("screens.accounts.notOwnRole") } : null,
      nameOffered ? { type: "roleName", role: role.id, name: roleLabel(role) } : null,
      nameOffered
        ? { type: "actions", actions: [{
          text: translate(flight === variantOf("role-rename", role.id) ? "screens.accounts.saving" : "screens.accounts.rename"),
          desactive: busy, target: { "role-rename": role.id },
        }] }
        : null,
      // WHAT THE ROLE HOLDS, SAID: twenty « Retirer » and « Donner » buttons left it to be deduced from the verbs.
      {
        type: "note",
        text: role.rights.length === 0
          ? translate("screens.accounts.roleHoldsNothing")
          : translate("screens.accounts.roleHolds", {
              count: role.rights.length,
              rights: RIGHTS.filter((right) => role.rights.includes(right)).map(say).join(", "),
            }),
      },
      {
        type: "actions",
        // THE RIGHTS HELD FIRST, each saying whether THIS role holds it; who holds it by default is the hint.
        actions: [...RIGHTS.filter((right) => role.rights.includes(right)), ...RIGHTS.filter((right) => !role.rights.includes(right))]
          .map((right) => {
            const held = role.rights.includes(right);
            return {
              text: translate(held ? "screens.accounts.withdraw" : "screens.accounts.grant", { right: say(right) }),
              mention: translate(flight === variantOf("role-right", [role.id, right, String(!held)].join(PART))
                ? "screens.accounts.saving" : held ? "screens.accounts.rightHeld" : "screens.accounts.rightNotHeld"),
              infobulle: translate(`access.holders.${right}`),
              // JUDGED AS THE SERVER JUDGES IT, on the WHOLE list the change leaves (`check_may_give_rights`): a
              // role holding a right beyond the manager's reach takes no other change than losing that right.
              desactive: busy || own || !withinReach(rightsAfter(role.rights, right, !held), manager),
              target: { "role-right": [role.id, right, String(!held)].join(PART) },
            };
          }),
      },
      deletable(role, roster, manager)
        ? { type: "actions", actions: [{
          text: translate(flight === variantOf("role-delete", role.id) ? "screens.accounts.roleDelete.deleting" : "screens.accounts.roleDelete.act"),
          ton: "danger", desactive: busy, target: { "role-delete": role.id },
        }] }
        : null,
    ],
  };
}

/**
 * Asks before a role is deleted, naming it (NE-DOIT-PAS-6).
 *
 * @param id The role.
 * @param name Its name, as the interface says it.
 */
function askToDelete(id: string, name: string): void {
  const translate = i18next.t.bind(i18next);
  dialog?.open({
    heading: translate("screens.accounts.roleDelete.heading", { name }),
    body: [{ type: "paragraph", runs: [{ text: translate("screens.accounts.roleDelete.body") }] }],
    actions: [
      { text: translate("screens.accounts.roleDelete.confirm"), tone: "danger", target: { "data-confirm-role-delete": id } },
      { text: translate("screens.accounts.roleDelete.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Deletes one role, then reads the roster again; a refusal is said in its code's words.
 *
 * @param client The cache.
 * @param id The role.
 */
async function deleteRole(client: QueryClient, id: string): Promise<void> {
  const tappedIn = currentPanel();
  const flown = fly(ROSTER_CHANGE, variantOf("role-delete", id), () => deleted(client, id, tappedIn));
  // « Suppression… » ON THE PANEL STILL OPEN, from the confirmation to the answer; a refusal gives the button back.
  panel?.redraw();
  if ((await flown) !== IN_FLIGHT) panel?.redraw();
}

/**
 * The deletion itself: the ask, then the roster read again or the refusal said.
 *
 * @param client The cache.
 * @param id The role.
 * @param tappedIn The panel the deletion was asked from.
 */
async function deleted(client: QueryClient, id: string, tappedIn: number | null): Promise<void> {
  try {
    const answer = await send("DELETE", `/api/v1/roles/${encodeURIComponent(id)}`);
    closePanelOf(tappedIn);
    if (answer === HELD) return;
    await client.refetchQueries({ queryKey: accountsQuery.queryKey });
    toast?.show({ message: i18next.t("screens.accounts.roleDelete.done") });
  } catch (failure) {
    // NEVER HELD, AND POSSIBLY DELIVERED: the roster is marked stale, so the next answer shows the truth.
    await client.invalidateQueries({ queryKey: accountsQuery.queryKey, refetchType: "none" });
    toast?.show({ message: neverHeldWords(failure, "screens.accounts.roleDelete.refused") });
  }
}

/**
 * Whether the roster holds what a panel is about: what a typed address asks before it reopens one.
 *
 * @param list The accounts or the roles.
 * @returns The holder, which answers by the id.
 */
function heldIn(list: "accounts" | "roles"): (id: string, cache: PanelCache) => boolean {
  return (id, cache) => (cache.held<Roster>(accountsQuery.queryKey)?.[list] ?? []).some((one) => one.id === id);
}

// THEY FOLLOW THE EVENTS (`RosterChanged`): what is typed in them stays, the same subject drawn again keeps its fields.
registerProducer("roster", {
  produce: accountPanel, needs: () => [accountsQuery, accountQuery], holds: heldIn("accounts"), followsEvents: true,
});
registerProducer("role", {
  produce: rolePanel, needs: () => [accountsQuery, accountQuery], holds: heldIn("roles"), followsEvents: true,
});

/**
 * Asks for one change, then reads the roster and the signed-in account again.
 *
 * IN FLIGHT FROM THE TAP: the panel, drawn again at once, says « Enregistrement… » on the control tapped and
 * turns the others off; drawn again at the answer, it says the roster the server holds.
 *
 * @param client The cache.
 * @param variant The verb tapped and what it carried.
 * @param ask The change.
 */
async function change(client: QueryClient, variant: string, ask: () => Promise<unknown>): Promise<void> {
  const flown = fly(ROSTER_CHANGE, variant, () => changed(client, ask));
  panel?.redraw();
  if ((await flown) !== IN_FLIGHT) panel?.redraw();
}

/**
 * The change itself: the ask, then the roster and the account read again, or the refusal said.
 *
 * @param client The cache.
 * @param ask The change.
 */
async function changed(client: QueryClient, ask: () => Promise<unknown>): Promise<void> {
  try {
    // KEPT BY THE OUTBOX ([850]): the change has not left, and « Enregistré. » over it said what was not.
    if ((await ask()) === HELD) return sayWriteHeld();
    // SAID AT THE ANSWER: a page left while the roster is read again took the sentence with it.
    toast?.show({ message: i18next.t("screens.accounts.saved") });
    await client.refetchQueries({ queryKey: accountsQuery.queryKey });
    await client.refetchQueries({ queryKey: accountQuery.queryKey });
    panel?.redraw();
  } catch (failure) {
    toast?.show({ message: neverHeldWords(failure, "screens.accounts.refused") });
  }
}

// A CHANGE OF THE ROSTER THAT ITS PAGE DID NOT SEE ANSWERED — loaded again, left, or held for want of a network — is
// said by the page that is told its answer, never as « Envoyé au serveur » alone.
onReplayed(({ path, failure }) => {
  if (!ROSTER_WRITE.test(path)) return false;
  sayInTurn(() => failure === undefined ? i18next.t("screens.accounts.saved") : refusalWords(failure, "screens.accounts.refused"));
  return true;
});

/**
 * Cuts one account's access or gives it back, then reads the roster again
 * (the operator, 2026-10-04). A refusal is said in its code's words.
 *
 * @param client The cache.
 * @param id The account.
 * @param allowed Whether it may sign in from now on.
 */
async function setAccess(client: QueryClient, id: string, allowed: boolean): Promise<void> {
  // THE SWITCH IS OFF WHILE ITS WRITE IS OUT (`accounts-page.tsx` reads the flight): a second tap sent the opposite.
  await fly(ROSTER_CHANGE, variantOf("account-access", id), () => accessSet(client, id, allowed));
}

/**
 * The access change itself.
 *
 * @param client The cache.
 * @param id The account.
 * @param allowed Whether it may sign in from now on.
 */
async function accessSet(client: QueryClient, id: string, allowed: boolean): Promise<void> {
  const name = client.getQueryData<Roster>(accountsQuery.queryKey)?.accounts.find((one) => one.id === id)?.name ?? id;
  try {
    const answer = await send("PUT", `/api/v1/accounts/${encodeURIComponent(id)}/access`, { signInAllowed: allowed });
    // HELD offline: nothing new to show until it departs, and the press is answered by saying so ([850]).
    if (answer === HELD) return sayWriteHeld();
    toast?.show({ message: i18next.t(allowed ? "screens.accounts.access.restored" : "screens.accounts.access.cutDone", { name }) });
    await client.refetchQueries({ queryKey: accountsQuery.queryKey });
  } catch (failure) {
    toast?.show({ message: neverHeldWords(failure, "screens.accounts.access.refused") });
  }
}

/**
 * Asks before an account's access is cut, naming it: the cut closes its sessions at once.
 *
 * @param client The cache.
 * @param id The account.
 */
function askToCut(client: QueryClient, id: string): void {
  const translate = i18next.t.bind(i18next);
  const name = client.getQueryData<Roster>(accountsQuery.queryKey)?.accounts.find((one) => one.id === id)?.name ?? id;
  dialog?.open({
    heading: translate("screens.accounts.access.cutHeading", { name }),
    body: [{ type: "paragraph", runs: [{ text: translate("screens.accounts.access.cutBody") }] }],
    actions: [
      { text: translate("screens.accounts.access.cutConfirm"), tone: "danger", run: () => void setAccess(client, id, false) },
      { text: translate("screens.accounts.access.cutCancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Asks before an account is made Admin, naming what the role gives: it bypasses every right, and one tap in a
 * list of roles handed it out.
 *
 * @param client The cache.
 * @param id The account.
 * @param give Gives the role, once confirmed.
 */
function askToMakeAdmin(client: QueryClient, id: string, give: () => void): void {
  const translate = i18next.t.bind(i18next);
  const name = client.getQueryData<Roster>(accountsQuery.queryKey)?.accounts.find((one) => one.id === id)?.name ?? id;
  dialog?.open({
    heading: translate("screens.accounts.makeAdmin.heading", { name }),
    body: [
      { type: "paragraph", runs: [{ text: translate("screens.accounts.makeAdmin.body") }] },
      { type: "warning", strong: translate("screens.accounts.makeAdmin.warning"), text: translate("screens.accounts.makeAdmin.warningRest") },
    ],
    actions: [
      { text: translate("screens.accounts.makeAdmin.confirm"), tone: "danger", run: give },
      { text: translate("screens.accounts.makeAdmin.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Declares « Comptes »' acts to the tap registry.
 *
 * @param client The cache the roster and the account are read from again.
 */
export function installRosterVerbs(client: QueryClient): void {
  installAccountDeletion(client);
  registerVerb("account-role", (value) => {
    const [id, role] = value.split(PART);
    const give = () => void change(client, variantOf("account-role", value),
      () => send("PATCH", `/api/v1/accounts/${encodeURIComponent(id)}`, { role }));
    const given = client.getQueryData<Roster>(accountsQuery.queryKey)?.roles.find((one) => one.id === role);
    // THE ONE ROLE THAT GIVES EVERYTHING ASKS FIRST; any other is given at the tap, and taken back by the next.
    if (given !== undefined && bypassesRights(given)) askToMakeAdmin(client, id, give);
    else give();
  });
  registerVerb("account-profile", (value) => {
    const [id, profile, shared] = value.split(PART);
    void change(client, variantOf("account-profile", value), () => send("PUT",
      `/api/v1/accounts/${encodeURIComponent(id)}/shared-profiles/${encodeURIComponent(profile)}`,
      { shared: shared === "true" }));
  });
  registerVerb("account-access", (value) => {
    const [id, allowed] = value.split(PART);
    // GIVING ACCESS BACK IS SENT ON THE TAP; cutting it closes every session of the account, and asks first.
    if (allowed === "true") void setAccess(client, id, true);
    else askToCut(client, id);
  });
  registerVerb("role-right", (value) => {
    const [id, right, on] = value.split(PART);
    // READ ONLY ONCE NOTHING IS OUT: the list sent is the whole one, and one read under a write is the old one.
    if (flightOf(ROSTER_CHANGE) !== undefined) return undefined;
    const address = `/api/v1/roles/${encodeURIComponent(id)}`;
    return change(client, variantOf("role-right", value), async () => {
      // OVER THE LIST THAT WAITS, when one does: the list is written whole, and one made over the served rights would
      // take back the right changed just before.
      const waiting = (await heldBody<{ rights?: Right[] }>("PATCH", address))?.rights;
      const roster = client.getQueryData<Roster>(accountsQuery.queryKey);
      const current = waiting ?? roster?.roles.find((one) => one.id === id)?.rights ?? [];
      return send("PATCH", address, { rights: rightsAfter(current, right as Right, on === "true") });
    });
    // THE ROLE, NOT THE RIGHT: a right given moves up among those held, and another stands under the finger.
  }, (value) => `role-rights:${value.split(PART)[0]}`);
  registerVerb("role-rename", (id) => {
    const { name, seenName } = typedRoleName(id);
    // A ROLE IS NEVER NAMELESS: said before anything is asked.
    if (!name) {
      toast?.show({ message: i18next.t("screens.accounts.nameRequired") });
      return;
    }
    void change(client, variantOf("role-rename", id), () => send("PATCH", `/api/v1/roles/${encodeURIComponent(id)}`, { name, seenName }));
  });
  // A CREATION OPENS ITS OWN PAGE (the operator, 2026-10-04): the tap creates
  // nothing, and nothing is made up for it.
  registerVerb("role-create", () => screens?.newRole());
  registerVerb("account-create", () => screens?.newAccount());
  registerVerb("role-delete", (id) => {
    const role = client.getQueryData<Roster>(accountsQuery.queryKey)?.roles.find((one) => one.id === id);
    askToDelete(id, role === undefined ? id : roleLabel(role));
  });
  registerVerb("confirm-role-delete", (id) => {
    dialog?.close();
    void deleteRole(client, id);
  });
}
