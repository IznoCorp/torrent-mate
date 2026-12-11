// The Système page draws again for what it reads, never because its host did.
//
// A page that follows its host's draws draws all its sections at each: when the host drew at every answer of
// a re-read, the pull's wheel outlived its reload on a slow processor (R223). No renderer that can update is
// installed here, so what is held is that React is told to skip the page when its parent draws.
import { describe, expect, it } from "vitest";
import { SystemPage } from "./page";

describe("SystemPage under a host that draws again", () => {
  it("is memoised, so only its own subscriptions draw it", () => {
    expect((SystemPage as unknown as { $$typeof?: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
  });
});
