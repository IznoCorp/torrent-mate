// The swipe row of a follow carries the follow's own key beside « Pause » and « Retirer » (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. The tab is rendered over two follows, one that names a provider and one that
// names none: the first row's acts must carry exactly its key (never the title two follows may share), and
// the second row must draw neither act — no title stands in for the key it lacks.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: undefined }),
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const silo: Follow = {
  title: "Silo", kind: "show", year: 2023, status: "acquiring", showStatus: "Continuing", addedAt: 1_700_000_000,
  nextAirDate: null, searches: 0, fresh: false, ids: { tvdb: 403245 }, poster: null,
};
const nameless: Follow = { ...silo, title: "Nameless", ids: {} };

/** The tab drawn over these follows. */
async function drawn(follows: Follow[]): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = follows;
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(FollowsTab));
}

/** The attributes of every element carrying `data-<verb>`. */
function actsOf(markup: string, verb: string): string[] {
  return [...markup.matchAll(/<[a-z]+\b([^>]*)>/g)].map(([, attributes]) => attributes)
    .filter((attributes) => attributes.includes(` data-${verb}="`));
}

describe("the swipe row of a follow", () => {
  it("carries the follow's key beside « Pause » and « Retirer »", async () => {
    const markup = await drawn([silo]);
    expect(actsOf(markup, "pause")).toHaveLength(1);
    expect(actsOf(markup, "pause")[0]).toContain('data-follow-key="tvdb:403245"');
    expect(actsOf(markup, "remove")).toHaveLength(1);
    expect(actsOf(markup, "remove")[0]).toContain('data-follow-key="tvdb:403245"');
  });

  it("draws neither act for a follow that names no provider", async () => {
    const markup = await drawn([silo, nameless]);
    expect(actsOf(markup, "pause")).toHaveLength(1);
    expect(actsOf(markup, "remove")).toHaveLength(1);
    expect(markup).not.toContain('data-pause="Nameless"');
    expect(markup).not.toContain('data-remove="Nameless"');
  });
});
