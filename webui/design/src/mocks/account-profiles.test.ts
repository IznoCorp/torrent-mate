// A shared Plex profile given to an account, as the layer judges it (the operator, 2027-01-02): Admin only, checked
// before the account; one profile for several accounts; a profile not offered is refused when given, never when taken.
import { beforeEach, describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { resolve } from "./router";
import { resetMockState } from "./state";
import { identityDials } from "./identity";

type Answer = {
  status?: number;
  coded?: { code: string };
  sharedProfiles?: number[];
  plexProfiles?: { id: number; name: string }[];
  accounts?: { id: string; sharedProfiles?: number[] }[];
};

/**
 * Asks one route the way the interface does.
 *
 * @param method The method.
 * @param path The address, under the contract's base.
 * @param body What is sent.
 * @returns What the layer answered: the result, or its refusal.
 */
function ask(method: string, path: string, body?: Record<string, unknown>): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route answers ${method} ${path}`);
  return found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body }) as Answer;
}

const MEMBER = "household-member";
const OTHER = "local-account";
const give = (account: string, profile: number, shared = true) =>
  ask("PUT", `/accounts/${account}/shared-profiles/${profile}`, { shared });

describe("setAccountSharedProfile", () => {
  beforeEach(() => resetMockState());

  it("gives one profile to several accounts, and takes it back from one", () => {
    const [profile] = ask("GET", "/accounts").plexProfiles!;
    expect(give(MEMBER, profile.id).sharedProfiles).toEqual([profile.id]);
    give(OTHER, profile.id);
    expect(give(MEMBER, profile.id, false).sharedProfiles).toEqual([]);
    const held = ask("GET", "/accounts").accounts!;
    expect(held.find((one) => one.id === OTHER)?.sharedProfiles).toEqual([profile.id]);
  });

  it("refuses a profile not offered, and takes back without asking for it", () => {
    expect(give(MEMBER, 999).coded?.code).toBe("account.profile_unknown");
    expect(give(MEMBER, 999, false).sharedProfiles).toEqual([]);
    expect(give("nobody", 999).coded?.code).toBe("account.unknown");
  });

  it("is an Admin's alone: refused first, and the roster says nothing of profiles", () => {
    identityDials.setIdentity(MEMBER);
    const answer = give("nobody", 1);
    expect([answer.status, answer.coded?.code]).toEqual([403, "account.profiles_admin_only"]);
    const roster = ask("GET", "/accounts");
    expect(roster.plexProfiles).toBeUndefined();
    expect(roster.accounts!.every((one) => one.sharedProfiles === undefined)).toBe(true);
  });
});
