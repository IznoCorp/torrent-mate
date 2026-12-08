// The Système page draws again for what it reads, never because its host did.
//
// The host draws again for every answer of a re-read (`useRights` follows the whole cache), and a page that
// followed it drew all its sections once per answer: on a slow processor the pull's wheel outlived its reload
// (R223). No renderer that can update is installed here, so what is held is that React is told to skip the
// page when its parent draws.
import { describe, expect, it } from "vitest";
import { SystemPage } from "./page";

describe("SystemPage under a host that draws again", () => {
  it("is memoised, so only its own subscriptions draw it", () => {
    expect((SystemPage as unknown as { $$typeof?: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
  });
});
