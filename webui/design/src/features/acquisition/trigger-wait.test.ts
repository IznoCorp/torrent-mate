// A complete download in no tunnel, with the automatic trigger off, is not « En vol » (row 403).
//
// The Rookie on tm-design: eight seasons downloaded, « arrivé » not reached, and
// `watch.enabled` false — « En cours » drew them « En vol » though nothing would
// take them. The trigger off by the configuration and by a person both hold them;
// the trigger on, a download still running, and a card already in a tunnel do not.
import { describe, expect, it } from "vitest";
import type { QueueCard } from "../../lib/engine-queue";
import { splitOnTrigger, triggerOff, type PipelineStatus } from "./trigger-wait";

const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"] as const;

/**
 * A card on its way, its ladder standing at one rung.
 *
 * @param title Its title.
 * @param current The rung it stands on.
 * @param state That rung's state.
 * @returns The card.
 */
function card(title: string, current: (typeof RUNGS)[number], state: string): QueueCard {
  const at = RUNGS.indexOf(current);
  const ladder = RUNGS.map((rung, index) => ({
    rung, state: index < at ? "done" : index === at ? state : "pending", at: null,
  }));
  return { title, secondaryLine: "", kind: "show", ids: null, poster: null, ladder } as QueueCard;
}

const rookie = card("The Rookie", "arrived", "pending");
const downloading = card("Silo", "downloading", "now");
const tunnelled = card("Severance", "arrived", "now");
const titles = (cards: QueueCard[]) => cards.map((one) => one.title);
const status = (fields: Partial<PipelineStatus>) => ({ state: "idle", ...fields }) as PipelineStatus;

describe("splitOnTrigger", () => {
  it("holds a complete download in no tunnel apart while the trigger is off, by either reason", () => {
    const cards = [downloading, rookie, tunnelled];
    const byConfiguration = triggerOff(status({ watcherEnabled: false, watcherConfigured: false }));
    const byPerson = triggerOff(status({ watcherEnabled: false, watcherConfigured: true }));
    expect([byConfiguration, byPerson]).toEqual(["configuration", "person"]);
    for (const off of [byConfiguration, byPerson]) {
      const split = splitOnTrigger(cards, off);
      expect([titles(split.flying), titles(split.waiting)]).toEqual([["Silo", "Severance"], ["The Rookie"]]);
    }
    const on = triggerOff(status({ watcherEnabled: true, watcherConfigured: true }));
    expect([on, triggerOff(undefined)]).toEqual([null, null]);
    expect(titles(splitOnTrigger(cards, on).flying)).toEqual(["Silo", "The Rookie", "Severance"]);
  });
});
