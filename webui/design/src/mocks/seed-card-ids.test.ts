// The fixture cards carry their own ids AS DATA (served-state P1), and the layer serves what the seed holds.
//
// WHAT MAKES THIS NON-VACUOUS. The seeds name an `acquisitionId` for each card of the three lists the acts
// edit; `onTheWire` must serve THAT id and not derive one from the title and season. Deleting an id from a
// seed, or deriving over it in the layer, changes what is served here. A card the seed gave none is still
// issued one, so a card created at run time (a search's find) keeps an acquisition.
import { describe, expect, it } from "vitest";
import BLOCKED from "./seeds/blocked.json" with { type: "json" };
import IN_FLIGHT from "./seeds/in-flight.json" with { type: "json" };
import TAKEABLE from "./seeds/takeable.json" with { type: "json" };
import { onTheWire, type HeldCard } from "./held-card";

const SEEDED = [...TAKEABLE, ...BLOCKED, ...IN_FLIGHT] as unknown as HeldCard[];

describe("the seeded cards' acquisitions", () => {
  it("are served as the seed holds them, one for each card", () => {
    for (const card of SEEDED) {
      expect(card.acquisitionId, card.title).toBeTruthy();
      expect(onTheWire(card).acquisitionId, card.title).toBe(card.acquisitionId);
    }
  });

  it("differ from card to card, so no two acts address one acquisition", () => {
    const served = SEEDED.map((card) => onTheWire(card).acquisitionId);
    expect(new Set(served).size).toBe(served.length);
  });

  it("are issued by the layer to a card the seed gave none", () => {
    const { acquisitionId: _given, ...bare } = SEEDED[0];
    expect(onTheWire(bare as HeldCard).acquisitionId).toMatch(/^wanted-/);
  });

  it("stay null for a card nobody asked for", () => {
    expect(onTheWire(SEEDED[0], true).acquisitionId).toBeNull();
  });
});
