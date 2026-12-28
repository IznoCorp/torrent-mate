// A follow other accounts asked for too is paused by each of them for itself (K3-G11).
//
// WHAT MAKES THIS NON-VACUOUS. `updateFollow` writes the status of the WHOLE follow, which is not
// the caller's to write while another account asked for it. The contract answers that with a 403
// whose code is `acquisition.follow_shared`, and an account that pilots every acquisition is the
// exception. Each leg calls the operation the way the interface does and reads the status AND the
// code: a handler that never refused, one that refused with another code, and one that refused a
// sole requester all fail here.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import FOLLOWS from "./seeds/follows.json";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { keyOfMedium } from "./follow-key";
import { adoptAccount, claimRequest } from "./identity";
import { resetMockState } from "./state";
import type { components } from "../contract/types";

type Account = components["schemas"]["Account"];

/** An ordinary account that pilots its own acquisitions and no one else's. */
const PILOT_OWN: Account = {
  id: "real-pilot-own",
  name: "pilot",
  email: "pilot@example.invalid",
  role: { id: "household", name: "Household", kind: "ordinary", rights: ["acquisition.request", "acquisition.pilot.own"] },
  signInKind: "plex",
  language: "fr",
  forbiddenWrites: [],
};

/** The same account with the right to pilot every acquisition. */
const PILOT_ANY: Account = {
  ...PILOT_OWN,
  id: "real-pilot-any",
  role: { ...PILOT_OWN.role, rights: [...PILOT_OWN.role.rights, "acquisition.pilot.any"] },
};

const follow = FOLLOWS.find((one) => one.kind === "show")!;
const PATH = `/acquisition/followed/${encodeURIComponent(keyOfMedium(follow) as string)}`;

/** Pauses the follow the way the interface does, and reads the answer as the wire carries it. */
function pause(): { status: number; payload: any } {
  const found = resolve(routes(), "PATCH", PATH);
  if (found === null) throw new Error(`no route PATCH ${PATH}`);
  const answer = found.route.handle({ path: PATH, parameters: found.parameters, query: new URLSearchParams(), body: { status: "disabled" } });
  return settled(200, answer as never) as { status: number; payload: any };
}

describe("pausing a follow other accounts asked for", () => {
  beforeEach(() => resetMockState());
  afterEach(() => adoptAccount(null));

  it("is refused 403 `acquisition.follow_shared` to an account that does not pilot every acquisition", () => {
    adoptAccount(PILOT_OWN);
    const answer = pause();
    expect(answer.status).toBe(403);
    expect(answer.payload.code).toBe("acquisition.follow_shared");
  });

  it("is allowed to an account that pilots every acquisition", () => {
    adoptAccount(PILOT_ANY);
    expect(pause().status).toBe(200);
  });

  it("is allowed to the one account that asked for the follow", () => {
    adoptAccount(PILOT_OWN);
    claimRequest(follow.title, false);
    expect(pause().status).toBe(200);
  });
});

describe("the settings of a follow somebody else asked for", () => {
  beforeEach(() => resetMockState());
  afterEach(() => adoptAccount(null));

  /** Writes one setting of the follow and reads the answer: the follow, or the refusal's status. */
  const write = (setting: string, body: Record<string, unknown>) => {
    const path = `${PATH}/${setting}`;
    const found = resolve(routes(), "PUT", path);
    if (found === null) throw new Error(`no route PUT ${path}`);
    return found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body });
  };

  it("lets who pilots every acquisition settle its VOSTFR exception, and no floor of its own", () => {
    // As an Admin's role does, it reads every follow: the answer is the follow.
    adoptAccount({ ...PILOT_ANY, role: { ...PILOT_ANY.role, rights: [...PILOT_ANY.role.rights, "acquisition.see.others", "acquisition.quality.own"] } });
    expect(write("profile", { subtitlesAccepted: true })).toMatchObject({ subtitlesAccepted: true });
    expect(write("profile", { subtitlesAccepted: false })).not.toHaveProperty("subtitlesAccepted");
    expect(write("profile", { override: { codecs: ["x264"] } })).toMatchObject({ profileOverride: { codecs: ["x264"] } });
    expect(write("profile", { override: {} })).not.toHaveProperty("profileOverride");
    expect(settled(200, write("profile", { floor: "1080p" }) as never).status).toBe(403);
  });

  it("refuses both to an account that neither asked for it nor pilots every one", () => {
    adoptAccount(PILOT_OWN);
    expect(settled(200, write("profile", { subtitlesAccepted: true }) as never).status).toBe(403);
    expect(settled(200, write("profile", { floor: "1080p" }) as never).status).toBe(403);
    expect(settled(200, write("profile", { override: {} }) as never).status).toBe(403);
  });

  it("keeps the profile in force when another account joins with its own", () => {
    const right = "acquisition.quality.own" as const;
    adoptAccount({ ...PILOT_ANY, role: { ...PILOT_ANY.role, rights: [...PILOT_ANY.role.rights, right] } });
    write("profile", { override: { codecs: ["x264"] } });

    adoptAccount({ ...PILOT_OWN, role: { ...PILOT_OWN.role, rights: [...PILOT_OWN.role.rights, right] } });
    const joined = resolve(routes(), "POST", "/acquisition/followed")!.route.handle({
      path: "/acquisition/followed", parameters: {}, query: new URLSearchParams(),
      body: { title: follow.title, kind: "show", profile: { floor: "1080p", override: { codecs: ["x265"] } } },
    });
    expect(joined).toMatchObject({ ownQuality: "1080p", profileOverride: { codecs: ["x264"] } });

    // NOW ONE OF ITS REQUESTERS, it may change it; a part left out stays.
    expect(write("profile", { subtitlesAccepted: true })).toMatchObject({ ownQuality: "1080p", profileOverride: { codecs: ["x264"] }, subtitlesAccepted: true });
    expect(write("profile", { floor: null, override: {} })).not.toHaveProperty("profileOverride");
  });

  it("creates a follow with the profile chosen for it, and refuses one to a role that chooses none", () => {
    const create = () => resolve(routes(), "POST", "/acquisition/followed")!.route.handle({
      path: "/acquisition/followed", parameters: {}, query: new URLSearchParams(),
      body: { title: "Quiet Harbour", kind: "movie", provider: "tmdb", providerId: 9100001,
        profile: { floor: "1080p", override: { sources: ["BluRay"] } } },
    });
    adoptAccount(PILOT_OWN);
    expect(settled(200, create() as never)).toMatchObject({ status: 403, payload: { code: "right.missing" } });

    adoptAccount({ ...PILOT_OWN, role: { ...PILOT_OWN.role, rights: [...PILOT_OWN.role.rights, "acquisition.quality.own"] } });
    expect(create()).toMatchObject({ ownQuality: "1080p", profileOverride: { sources: ["BluRay"] } });
  });
});
