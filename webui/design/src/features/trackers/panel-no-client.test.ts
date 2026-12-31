// The panel of a tracker the engine has no client for says why it is off, in its « Statut » fact: a bare « Désactivé »
// there would read as the operator's own switch (`stateOf` in `panel-tracker.ts`).
import { describe, expect, it } from "vitest";
import "../../i18n";
import i18next from "i18next";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { producerFor, type FactLine, type PanelDescriptor } from "../../ui/panel/contract";
import "./panel-tracker";
import type { Tracker } from "./queries";
import { TRACKERS_KEY } from "../../lib/query-keys";

const seeded = TRACKERS[0] as unknown as Tracker;
const noClient: Tracker = { ...seeded, name: "lacale", enabled: true, disabled: { by: "noClient", reason: null, since: null } };
const byOperator: Tracker = { ...seeded, name: "lacale", enabled: false, disabled: { by: "operator", reason: null, since: null } };

// THE SENTENCE, WRITTEN OUT: reading it from the catalogue would make the test agree with the code.
// french-ok: the sentence the panel's state must carry (its apostrophe hides a trailing pragma from the scan)
const WHY = "TorrentMate n'a pas de client pour ce tracker : son bloc dans la configuration ne fait rien.";

/** The tracker's panel, built over one tracker the cache holds. */
function panelOf(tracker: Tracker): PanelDescriptor {
  const cache = { held: (key: readonly unknown[]) => (key === TRACKERS_KEY ? ([tracker] as never) : undefined) };
  const descriptor = producerFor("tracker")!(tracker.name, cache);
  expect(descriptor).not.toBeNull();
  return descriptor!;
}

/** What the panel's first fact, the state, says. */
function stateOf(tracker: Tracker): string {
  const [facts] = panelOf(tracker).blocs ?? [];
  return (facts as { lignes: FactLine[] }).lignes[0].v;
}

describe("the panel of a tracker the engine has no client for", () => {
  it("says it is off and why, in its state", () => {
    void i18next.changeLanguage("fr");

    expect(stateOf(noClient)).toBe(`Désactivé — ${WHY}`); // french-ok: the state word the reason follows
  });

  it("says no reason for a tracker the operator switched off", () => {
    void i18next.changeLanguage("fr");

    expect(stateOf(byOperator)).toBe("Désactivé"); // french-ok: the bare state word
  });
});
