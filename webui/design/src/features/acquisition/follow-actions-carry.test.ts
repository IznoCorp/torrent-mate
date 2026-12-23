// What the follow panel's acts carry beside their verb, and when they are not offered (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. The acts are read off the descriptors the panel derives from its facts. Each act
// is read twice: with the id its card serves, where its target must carry exactly that id (never the title),
// and with none, where it must be absent — an act that stood in for the missing id by the title would be
// offered, and one that dropped the id would carry nothing.
import { describe, expect, it, vi } from "vitest";
import type { FollowFacts } from "./follow-facts";
import { primaryAction, secondaryActions } from "./follow-actions";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const TITLE = "Severance";

/** Facts of a medium nothing is happening to, over which a test turns on what it needs. */
function facts(over: Partial<FollowFacts>): FollowFacts {
  return {
    follow: { title: TITLE, kind: "show", status: "pending", ids: { tvdb: 1 } },
    seasons: [], seasonsPending: false, catalogue: null, isFilm: false, kindKnown: true, incomplete: false, isFollowed: false,
    inLibrary: false, stage: null, toTake: false, toResolve: false, toProfile: false, plexMatch: false,
    plexNotFound: false, tunnelError: false, errorMedium: null, setAsideMedium: null, resolveMedium: null,
    closure: null, journeyId: null, closureJourneyId: null, followKey: null, takeAcquisitionId: null,
    setAside: false, hasSheet: false, followOffer: null, fraction: null, origin: null, journey: TITLE,
    ...over,
  } as unknown as FollowFacts;
}

/** The targets of every act the panel offers, the primary first. */
function targets(over: Partial<FollowFacts>): Record<string, string>[] {
  const all = facts(over);
  return [primaryAction(all), ...secondaryActions(all)]
    .filter((act) => act !== null)
    .map((act) => act!.target as Record<string, string>);
}

/** The target of the act of one verb, or undefined when the panel does not offer it. */
function actOf(over: Partial<FollowFacts>, verb: string): Record<string, string> | undefined {
  return targets(over).find((target) => verb in target);
}

describe("the Plex and relaunch acts of the follow panel", () => {
  it("carry the card's own journey when Plex found nothing: « Corriger », « Revérifier », « Abandonner »", () => {
    const over = { plexNotFound: true, journeyId: "tunnel-1" };
    expect(actOf(over, "plex-correct")?.["journey-id"]).toBe("tunnel-1");
    expect(actOf(over, "journey-requeue")?.["journey-id"]).toBe("tunnel-1");
    expect(actOf(over, "plex-abandon")?.["journey-id"]).toBe("tunnel-1");
  });

  it("are not offered, when Plex found nothing, on a card no tunnel carries", () => {
    const over = { plexNotFound: true, journeyId: null };
    expect(actOf(over, "plex-correct")).toBeUndefined();
    expect(actOf(over, "journey-requeue")).toBeUndefined();
    expect(actOf(over, "plex-abandon")).toBeUndefined();
  });

  it("carry the card's own journey on a match to confirm: « Confirmer », « Corriger »", () => {
    const over = { plexMatch: true, journeyId: "tunnel-2" };
    expect(actOf(over, "plex-confirm")?.["journey-id"]).toBe("tunnel-2");
    expect(actOf(over, "plex-correct")?.["journey-id"]).toBe("tunnel-2");
  });

  it("are not offered on a match to confirm when no tunnel carries the card", () => {
    const over = { plexMatch: true, journeyId: null };
    expect(actOf(over, "plex-confirm")).toBeUndefined();
    expect(actOf(over, "plex-correct")).toBeUndefined();
  });

  it("carry the journey of a step that cannot finish: « Relancer »", () => {
    expect(actOf({ tunnelError: true, journeyId: "tunnel-3" }, "journey-requeue")?.["journey-id"]).toBe("tunnel-3");
  });

  it("do not offer « Relancer » on a step no tunnel carries", () => {
    expect(actOf({ tunnelError: true, journeyId: null }, "journey-requeue")).toBeUndefined();
  });
});

describe("« Marquer comme vu » of a closed tunnel", () => {
  it("carries the closed tunnel's own journey, not the open card's", () => {
    const over = { closure: "Severance|S02E01", closureJourneyId: "tunnel-closed", journeyId: "tunnel-open" };
    expect(actOf(over, "closure-seen")?.["journey-id"]).toBe("tunnel-closed");
  });

  it("is not offered when the closed tunnel serves no journey", () => {
    expect(actOf({ closure: "Severance|S02E01", closureJourneyId: null, journeyId: "tunnel-open" }, "closure-seen"))
      .toBeUndefined();
  });
});

describe("the primary search act of a followed medium", () => {
  it("carries the follow's key and the card's acquisition", () => {
    const target = actOf({ isFollowed: true, followKey: "tvdb:1", takeAcquisitionId: "wanted-1" }, "sheetprim");
    expect(target).toMatchObject({ "follow-key": "tvdb:1", "acquisition-id": "wanted-1" });
  });

  it("carries an empty acquisition for a follow no card waits on, and still the key", () => {
    const target = actOf({ isFollowed: true, followKey: "tvdb:1", takeAcquisitionId: null }, "sheetprim");
    expect(target).toMatchObject({ "follow-key": "tvdb:1", "acquisition-id": "" });
  });

  it("is not offered for a follow that names no provider", () => {
    expect(actOf({ isFollowed: true, followKey: null }, "sheetprim")).toBeUndefined();
  });
});

describe("« Mettre en pause » and « Retirer le suivi » of the follow panel", () => {
  it("carry the follow's key, never only its title", () => {
    const over = { isFollowed: true, followKey: "tvdb:1" };
    expect(actOf(over, "pause")).toEqual({ pause: TITLE, "follow-key": "tvdb:1" });
    expect(actOf(over, "remove")).toEqual({ remove: TITLE, "follow-key": "tvdb:1" });
  });

  it("are not offered for a follow that names no provider", () => {
    const over = { isFollowed: true, followKey: null };
    expect(actOf(over, "pause")).toBeUndefined();
    expect(actOf(over, "remove")).toBeUndefined();
  });
});

describe("« Compléter → Acquisitions » (row 836, L1)", () => {
  it("carries the follow's key on a followed incomplete series, which it searches", () => {
    expect(actOf({ incomplete: true, isFollowed: true, followKey: "tvdb:1" }, "complete")?.["follow-key"]).toBe("tvdb:1");
  });

  it("carries no key on an incomplete series nobody follows", () => {
    expect(actOf({ incomplete: true, isFollowed: false, followKey: null }, "complete")?.["follow-key"]).toBeUndefined();
  });
});
