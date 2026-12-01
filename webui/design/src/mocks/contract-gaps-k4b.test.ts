// The layer answers the tunnels' gaps as the contract closes them (K4b-G1 to K4b-G11).
//
// WHAT MAKES THIS NON-VACUOUS. Each operation is asked the way the interface asks it, in both
// worlds the dial serves, and every card, rung and decision it answers is read — never the first
// one alone. A journey is asked by the key its card SERVES, and the same key composed from the
// title is refused; the reasons, kinds and times are held against the contract's own enums.
import { beforeEach, describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";
import { acquisitionKey } from "../lib/arrival-slots";
import { offeredActs } from "../features/acquisition/act-rights";
import { rightsOf, type Right } from "../lib/rights";
import type { Schemas } from "../lib/contract-schemas";

type Answer = { status: number; payload: any };
type Card = Record<string, any>;
type Rung = Record<string, any>;

const SCHEMAS = (contract as any).components.schemas;
const WORLDS: Record<string, string>[] = [{}, { scenario: "loaded" }];
const QUEUE_BUCKETS = ["takeable", "blocked", "inFlight", "arrivals"];
const STAGING_BUCKETS = ["stuck", "moving", "settled"];

/**
 * Calls one operation as the interface would.
 *
 * @param method The method.
 * @param path The path, its identifier already encoded.
 * @param query The query, if any.
 * @param body The request body, if any.
 * @returns The answer.
 */
function call(
  method: string,
  path: string,
  query: Record<string, string> = {},
  body?: unknown,
): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const answer = found.route.handle({
    path,
    parameters: found.parameters,
    query: new URLSearchParams(query),
    body,
  });
  return settled(200, answer as never) as Answer;
}

/**
 * Every card the queue and the staging answer, in one world.
 *
 * @param world The dial's query.
 * @returns The cards.
 */
function everyCard(world: Record<string, string>): Card[] {
  const queue = call("GET", "/acquisition/to-handle", world).payload;
  const staging = call("GET", "/staging/media", world).payload;
  return [
    ...QUEUE_BUCKETS.flatMap((bucket) => queue[bucket] as Card[]),
    ...STAGING_BUCKETS.flatMap((bucket) => staging[bucket] as Card[]),
  ];
}

/**
 * Every rung of a ladder, and every step the rungs carry, depth first.
 *
 * @param ladder The rungs.
 * @returns Them all.
 */
function everyRung(ladder: Rung[] | undefined): Rung[] {
  return (ladder ?? []).flatMap((rung) => [rung, ...everyRung(rung.steps)]);
}

beforeEach(() => resetMockState());

describe("journeys are addressed by the opaque key their card serves (K4b-G1)", () => {
  // NULL EXACTLY WHILE NO TUNNEL CARRIES IT (ruled 2026-11-29, review of torrent-mate#963 finding 4):
  // searching, no release, downloading — no rung from « arrivé » on was reached. Every other card
  // serves an opaque key, neither its title nor its acquisition's key.
  it("serves a journeyId exactly on the cards a tunnel carries, null on the others", () => {
    const tunnelRungs = ["arrived", "identified", "shelved", "verified"];
    const unreached = ["pending", "skipped"];
    const untunnelled: string[] = [];
    for (const world of WORLDS) {
      const cards = everyCard(world);
      expect(cards.length).toBeGreaterThan(0);
      for (const card of cards) {
        const tunnelled =
          card.closure != null ||
          card.ladder === undefined ||
          (card.ladder as Rung[]).some(
            (rung) =>
              tunnelRungs.includes(rung.rung) &&
              !unreached.includes(rung.state),
          );
        if (!tunnelled) {
          untunnelled.push(card.title);
          expect(card.journeyId, card.title).toBeNull();
          continue;
        }
        expect(typeof card.journeyId, card.title).toBe("string");
        expect(card.journeyId).not.toBe(card.title);
        expect(card.journeyId).not.toBe(acquisitionKey(card as never));
      }
    }
    expect(untunnelled.length).toBeGreaterThan(0);
  });

  // NULL FOR AN ARRIVAL NO ACQUISITION ASKED FOR (contract `QueueCard.acquisitionId`, review of
  // torrent-mate#963 r3 finding 1): a folder dropped in the staging area by hand, and a torrent added
  // directly in the download client (`requester.via` « qbittorrent ») — the server's card has no
  // wanted row for either. The queue's arrivals say which is which; the staging serves one medium the
  // same answer the queue does.
  it("serves a null acquisitionId on a direct add and on a folder dropped by hand, a string on the others", () => {
    const byHand: string[] = [];
    const direct: string[] = [];
    for (const world of WORLDS) {
      const queue = call("GET", "/acquisition/to-handle", world).payload;
      const answered = new Map<string, unknown>();
      for (const card of QUEUE_BUCKETS.flatMap(
        (bucket) => queue[bucket] as Card[],
      )) {
        if (
          card.droppedByHand === true ||
          card.requester?.via === "qbittorrent"
        ) {
          (card.droppedByHand === true ? byHand : direct).push(card.title);
          expect(card.acquisitionId, card.title).toBeNull();
        } else {
          expect(typeof card.acquisitionId, card.title).toBe("string");
          expect(card.acquisitionId).not.toBe(card.title);
          expect(card.acquisitionId).not.toBe(acquisitionKey(card as never));
        }
        answered.set(card.title, card.acquisitionId);
      }
      const staging = call("GET", "/staging/media", world).payload;
      for (const card of STAGING_BUCKETS.flatMap(
        (bucket) => staging[bucket] as Card[],
      )) {
        if (answered.has(card.title))
          expect(card.acquisitionId, card.title).toBe(answered.get(card.title));
      }
    }
    expect(byHand.length).toBeGreaterThan(0);
    expect(direct.length).toBeGreaterThan(0);
  });

  it("answers a card's own ladder when its journey is asked by that key", () => {
    for (const world of WORLDS) {
      // A card no tunnel carries has no journey to ask: its own `ladder` is its journey (K4b-G1).
      for (const card of everyCard(world).filter(
        (one) => one.ladder !== undefined && one.journeyId != null,
      )) {
        const journey = call(
          "GET",
          `/acquisition/journeys/${encodeURIComponent(card.journeyId)}`,
        );
        expect(journey.status, card.title).toBe(200);
        expect(journey.payload).toEqual(card.ladder);
      }
    }
  });

  it("refuses a journey asked by a title, as a server knows no title", () => {
    const answer = call(
      "GET",
      `/acquisition/journeys/${encodeURIComponent("Silo")}`,
    );

    expect(answer.status).toBe(400);
  });

  it.each([
    ["GET", "/acquisition/journeys/{journeyId}"],
    ["POST", "/acquisition/journeys/{journeyId}/requeue"],
    ["POST", "/acquisition/journeys/{journeyId}/rescrape"],
    ["POST", "/acquisition/journeys/{journeyId}/plex-match"],
    ["POST", "/acquisition/journeys/{journeyId}/closure/seen"],
  ])("routes %s %s by the journey's key", (method, template) => {
    expect(
      routes().some(
        (one) => one.method === method && one.template === template,
      ),
    ).toBe(true);
    expect(
      (contract as any).paths[template]?.[method.toLowerCase()],
    ).toBeDefined();
  });

  // BY THE ACQUISITION, NOT THE JOURNEY (ruled 2026-11-29): the standard cover is a season pack
  // downloading, which no tunnel carries yet — its journeyId is null, its acquisitionId is not.
  it("names a covering acquisition by its acquisitionId, one the queue serves, downloading or not (K4b-G4)", () => {
    const covered = WORLDS.flatMap(everyCard).filter(
      (card) => card.absorbedBy != null,
    );
    expect(covered.length).toBeGreaterThan(0);
    let untunnelledCover = false;
    for (const world of WORLDS) {
      const cards = everyCard(world);
      for (const card of cards.filter((one) => one.absorbedBy != null)) {
        const cover = cards.find(
          (one) => one.acquisitionId === card.absorbedBy,
        );
        expect(cover, card.title).toBeDefined();
        untunnelledCover ||= cover?.journeyId === null;
      }
    }
    expect(untunnelledCover).toBe(true);
  });
});

describe("a card carries facts, not the interface's copy (K4b-G2)", () => {
  it("answers no reason sentence, no chip and no strip on any card", () => {
    for (const world of WORLDS) {
      for (const card of everyCard(world)) {
        expect(Object.keys(card), card.title).not.toEqual(
          expect.arrayContaining(["reason"]),
        );
        expect(Object.keys(card), card.title).not.toEqual(
          expect.arrayContaining(["chip"]),
        );
        expect(Object.keys(card), card.title).not.toEqual(
          expect.arrayContaining(["strip"]),
        );
      }
    }
  });

  it("declares none of them, and no longer requires the line", () => {
    const card = SCHEMAS.QueueCard;
    expect(Object.keys(card.properties)).not.toEqual(
      expect.arrayContaining(["reason"]),
    );
    expect(Object.keys(card.properties)).not.toEqual(
      expect.arrayContaining(["chip"]),
    );
    expect(Object.keys(card.properties)).not.toEqual(
      expect.arrayContaining(["strip"]),
    );
    expect(card.required).not.toContain("secondaryLine");
    expect(card.required).toContain("journeyId");
  });
});

describe("times are epoch seconds, formatted by the interface (K4b-G3)", () => {
  it("answers every rung with `at`, a number or null, and never a `when`", () => {
    for (const world of WORLDS) {
      for (const card of everyCard(world)) {
        for (const rung of everyRung(card.ladder)) {
          expect(rung, card.title).not.toHaveProperty("when");
          expect(
            rung.at === null || typeof rung.at === "number",
            `${card.title} ${rung.rung}`,
          ).toBe(true);
          if (rung.state === "pending")
            expect(rung.at, `${card.title} ${rung.rung}`).toBeNull();
        }
      }
    }
  });

  it("answers every decision with `at`, a number, and never a `when`", () => {
    const { pending, settled: done } = call("GET", "/decisions/").payload;
    expect(pending.length + done.length).toBeGreaterThan(0);
    for (const decision of [...pending, ...done]) {
      expect(decision, decision.folder).not.toHaveProperty("when");
      expect(typeof decision.at, decision.folder).toBe("number");
    }
  });
});

describe("the resolve has its inverse (K4b-G5)", () => {
  it("puts a resolved decision back among the pending ones, its candidates whole", () => {
    const before = call("GET", "/decisions/").payload.pending[0];
    call(
      "POST",
      `/decisions/${encodeURIComponent(before.folder)}/resolve`,
      {},
      {
        provider: before.candidates[0].provider,
        providerId: before.candidates[0].id,
      },
    );
    const settledId = call("GET", "/decisions/").payload.settled.find(
      (one: { folder: string }) => one.folder === before.folder,
    ).id;

    const answer = call(
      "POST",
      `/decisions/${encodeURIComponent(settledId)}/unresolve`,
    );

    const after = call("GET", "/decisions/").payload;
    expect(answer.status).toBe(200);
    expect(
      after.pending.find(
        (one: { folder: string }) => one.folder === before.folder,
      )?.candidates,
    ).toEqual(before.candidates);
    expect(
      after.settled.some(
        (one: { folder: string }) => one.folder === before.folder,
      ),
    ).toBe(false);
  });

  it("refuses to undo what no resolve settled", () => {
    const pending = call("GET", "/decisions/").payload.pending[0];

    expect(
      call("POST", `/decisions/${encodeURIComponent(pending.folder)}/unresolve`)
        .status,
    ).toBe(409);
  });

  // REGRESSION (review of torrent-mate#963, finding 6): a resolve's window closes once the
  // decision moved on — reopened by « Corriger », or settled again — as the contract says.
  it("refuses to undo a resolve once the decision was reopened, or settled again", () => {
    const before = call("GET", "/decisions/").payload.pending[0];
    const id = encodeURIComponent(before.folder);
    const pick = {
      provider: before.candidates[0].provider,
      providerId: before.candidates[0].id,
    };
    call("POST", `/decisions/${id}/resolve`, {}, pick);
    expect(call("POST", `/decisions/${id}/reopen`).status).toBe(200);

    expect(call("POST", `/decisions/${id}/unresolve`).status).toBe(409);

    call("POST", `/decisions/${id}/resolve`, {}, pick);
    call("POST", `/decisions/${id}/reopen`);
    call("POST", `/decisions/${id}/dismiss`);

    expect(call("POST", `/decisions/${id}/unresolve`).status).toBe(409);
  });
});

describe("the closed sets are enums of the contract (K4b-G7, K4b-G8)", () => {
  it("answers every decision's kind in the contract's enum, movie or show", () => {
    expect(SCHEMAS.PendingDecision.properties.kind.enum).toEqual([
      "movie",
      "show",
    ]);
    expect(SCHEMAS.SettledDecision.properties.kind.enum).toEqual([
      "movie",
      "show",
    ]);
    const { pending, settled: done } = call("GET", "/decisions/").payload;
    for (const decision of [...pending, ...done])
      expect(["movie", "show"]).toContain(decision.kind);
  });

  it("answers every rung's reason in the contract's enum", () => {
    const reasons: string[] = SCHEMAS.BlockReason.enum;
    expect(reasons).toEqual(
      expect.arrayContaining([
        "identity_pending",
        "plex_match",
        "step_error",
        "queued",
      ]),
    );
    for (const world of WORLDS) {
      for (const card of everyCard(world)) {
        for (const rung of everyRung(card.ladder).filter(
          (one) => one.reason != null,
        )) {
          expect(reasons, `${card.title} ${rung.rung}`).toContain(rung.reason);
        }
      }
    }
  });
});

describe("the pipeline carries no label map (K4b-G9)", () => {
  it("answers no `triggers`, and declares none", () => {
    expect(call("GET", "/pipeline/status").payload).not.toHaveProperty(
      "triggers",
    );
    expect(SCHEMAS.Pipeline.properties).not.toHaveProperty("triggers");
  });
});

describe("a card names its staged medium, its kind when known (row 106)", () => {
  // THE STAGING VERBS ARE ADDRESSED BY THE CARD'S OWN ID: a server's is the folder's, opaque, and a
  // title names nothing it knows. Null exactly where no staged folder backs the card.
  it("serves a mediaId on the cards a tunnel carries, null on the others", () => {
    const staged: string[] = [];
    for (const world of WORLDS) {
      for (const card of everyCard(world)) {
        expect(card, card.title).toHaveProperty("mediaId");
        if (card.journeyId === null) {
          expect(card.mediaId, card.title).toBeNull();
          continue;
        }
        expect(typeof card.mediaId, card.title).toBe("string");
        staged.push(card.mediaId);
      }
    }
    expect(staged.length).toBeGreaterThan(0);
  });

  // NON-VACUOUS: the copies read answers any id, so the served id is held against verbs that find the
  // folder by it — the deletion takes the card out, the same verb on another id takes nothing.
  it("addresses the card's own folder by its served mediaId, and no folder by another id", () => {
    for (const world of WORLDS) {
      const { stuck } = call("GET", "/staging/media", world).payload;
      expect((stuck as Card[]).length, JSON.stringify(world)).toBeGreaterThan(
        0,
      );
      for (const card of stuck as Card[]) {
        resetMockState();
        const elsewhere = call(
          "DELETE",
          `/staging/media/${encodeURIComponent(`${card.mediaId}-elsewhere`)}`,
          world,
        );
        expect(elsewhere.payload.ok, card.title).toBe(false);
        const deleted = call(
          "DELETE",
          `/staging/media/${encodeURIComponent(card.mediaId)}`,
          world,
        );
        expect(deleted.payload.ok, card.title).toBe(true);
        const left = call("GET", "/staging/media", world).payload
          .stuck as Card[];
        expect(
          left.map((one) => one.mediaId),
          card.title,
        ).not.toContain(card.mediaId);
      }
    }
  });

  it("answers a reclassification with the id its restore is addressed by, not the folder's old one", () => {
    const [card] = call("GET", "/staging/media").payload.stuck as Card[];
    const [{ name: destination }] = call(
      "GET",
      "/staging/destinations",
    ).payload;
    const filed = call(
      "POST",
      `/staging/media/${encodeURIComponent(card.mediaId)}/reclassify`,
      {},
      { destination },
    );
    expect(filed.payload).toMatchObject({ ok: true, destination });
    expect(typeof filed.payload.mediaId).toBe("string");
    expect(filed.payload.mediaId).not.toBe(card.mediaId);
    expect(
      call(
        "DELETE",
        `/staging/media/${encodeURIComponent(card.mediaId)}/reclassify`,
      ).payload.ok,
    ).toBe(false);
    expect(
      call(
        "DELETE",
        `/staging/media/${encodeURIComponent(filed.payload.mediaId)}/reclassify`,
      ).payload.ok,
    ).toBe(true);
    const back = call("GET", "/staging/media").payload.stuck as Card[];
    expect(back.map((one) => one.mediaId)).toContain(card.mediaId);
  });

  it("declares mediaId required and nullable, and a kind nothing says as null", () => {
    expect(SCHEMAS.QueueCard.required).toContain("mediaId");
    expect(SCHEMAS.QueueCard.properties.mediaId.type).toEqual([
      "string",
      "null",
    ]);
    expect(SCHEMAS.QueueCard.properties.kind.type).toEqual(["string", "null"]);
    expect(SCHEMAS.QueueCard.properties.kind.enum).toEqual([
      "movie",
      "show",
      null,
    ]);
  });
});

describe("the pipeline serves facts, not copy (row 106, D-L08-5)", () => {
  it("names each step by its code alone, and declares no words for it", () => {
    const { steps } = call("GET", "/pipeline/status").payload;
    expect(steps.length).toBeGreaterThan(0);
    for (const step of steps) expect(Object.keys(step)).toEqual(["name"]);
    expect(Object.keys(SCHEMAS.PipelineStep.properties)).toEqual(["name"]);
  });

  it("answers the last run's start and duration in seconds, each step's outcome and counts", () => {
    const { last } = call("GET", "/pipeline/status").payload;
    expect(typeof last.when).toBe("number");
    expect(typeof last.duration).toBe("number");
    for (const fact of last.facts) {
      expect(fact).not.toHaveProperty("result");
      expect(fact).not.toHaveProperty("secondaryLine");
    }
    expect(
      last.facts.some(
        (fact: Record<string, unknown>) => typeof fact.status === "string",
      ),
    ).toBe(true);
  });

  it("answers last null on a fresh install, where the history holds no run", async () => {
    const { mockDials } = await import("./state");
    mockDials.setHistoryEmpty(true);
    expect(call("GET", "/pipeline/status").payload.last).toBeNull();
    mockDials.setHistoryEmpty(false);
    expect(call("GET", "/pipeline/status").payload.last).not.toBeNull();
  });

  it("declares last nullable — no run yet is null, never an empty placeholder", () => {
    expect(SCHEMAS.Pipeline.properties.last.oneOf).toEqual([
      { $ref: "#/components/schemas/PipelineRunSummary" },
      { type: "null" },
    ]);
    expect(SCHEMAS.PipelineRunSummary.properties.when.type).toBe("number");
    expect(SCHEMAS.PipelineRunSummary.properties.duration.type).toBe("number");
    expect(SCHEMAS.PipelineFact.properties).not.toHaveProperty("result");
    expect(SCHEMAS.PipelineFact.properties).not.toHaveProperty("secondaryLine");
  });
});

describe("« Marquer comme vu » is the account's own write (K4b-G11)", () => {
  /**
   * An account holding exactly the rights named.
   *
   * @param rights The role's rights.
   * @returns The account's rights.
   */
  function holding(rights: Right[]) {
    const role = {
      id: "r",
      name: "r",
      kind: "ordinary",
      rights,
    } as Schemas["Role"];
    return rightsOf({
      id: "a",
      name: "a",
      email: "a@example.invalid",
      avatar: "",
      role,
      signInKind: "plex",
      language: "en",
      forbiddenWrites: [],
    });
  }

  it("is offered to any signed-in account, as the server serves it — no right asked", () => {
    const acts = [{ target: { "closure-seen": "Silo|S03E07" } }];

    expect(offeredActs(acts, {}, holding(["library.read"]))).toHaveLength(1);
  });
});
