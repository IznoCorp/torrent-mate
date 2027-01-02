// A show proposed to leave, answered by one account and read by another: each follower's own, on the layer as on the
// server (`tests/unit/app/acquisition/test_long_waits.py`).
//
// WHAT MAKES THIS NON-VACUOUS. Two accounts follow the same show on one layer: « Garder » by one must leave the other's
// proposal standing, and leaving the show must take only one's own away.
import { beforeEach, describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { identityDials } from "./identity";
import { mockState, resetMockState } from "./state";

type Method = "GET" | "POST" | "DELETE";
const ADMIN = "camille";
const LEA = "household-member";
const KEY = "tvdb:292174";
const FOLLOW = `/acquisition/followed/${encodeURIComponent(KEY)}`;

/** Calls the layer as an account. */
function call(as: string, method: Method, path: string, body?: unknown): { status: number; payload: any } {
  identityDials.setIdentity(as);
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  return settled(200, found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body: body as never }) as never) as never;
}

const proposed = (as: string) => call(as, "GET", "/acquisition/to-handle").payload.longWaits.map((one: any) => one.key);

describe("a show nothing has come of for two years", () => {
  beforeEach(() => {
    resetMockState();
    const { title, kind } = mockState().follows.find((one) => String(one.ids?.tvdb) === "292174")!;
    call(LEA, "POST", "/acquisition/followed", { title, kind, provider: "tvdb", providerId: 292174 });
  });

  it("is proposed to each account that follows it", () => {
    expect(proposed(ADMIN)).toEqual([KEY]);
    expect(proposed(LEA)).toEqual([KEY]);
    expect(proposed("plex-without-rights")).toEqual([]);
  });

  it("is kept by one alone, and asked twice it answers the same", () => {
    expect(call(LEA, "POST", `${FOLLOW}/keep`).status).toBe(200);
    expect(call(LEA, "POST", `${FOLLOW}/keep`).status).toBe(200);
    expect(proposed(LEA)).toEqual([]);
    expect(proposed(ADMIN)).toEqual([KEY]);
  });

  it("leaves with the follow of the one who leaves it", () => {
    expect(call(ADMIN, "DELETE", FOLLOW).status).toBe(200);
    expect(proposed(ADMIN)).toEqual([]);
    expect(proposed(LEA)).toEqual([KEY]);
  });

  it("is refused to whoever does not follow it, and for a show nobody follows", () => {
    call(LEA, "DELETE", FOLLOW);
    expect(call(LEA, "POST", `${FOLLOW}/keep`).status).toBe(403);
    expect(call(ADMIN, "POST", "/acquisition/followed/tvdb%3A1/keep").status).toBe(404);
  });
});
