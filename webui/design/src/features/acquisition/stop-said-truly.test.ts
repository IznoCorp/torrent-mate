// What a stopped medium says: its cause where the server names it, the disk that lacks the room, no red on a wait.
//
// WHAT MAKES THIS NON-VACUOUS. Every state was read on the built application (lot DD): a refused key read « L'étape
// « Identification » a échoué », a missing disk was offered « Résoudre → », and both wore the red of a failure.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { followFacts } from "./follow-facts";
import { primaryAction } from "./follow-actions";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

const held = vi.hoisted(() => ({ blocked: [] as unknown[] }));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: held.blocked, stuck: [], moving: [], settled: [], inFlight: [] }),
}));

const TITLE = "Glass Harbour";
const GIB = 1024 ** 3;

/** A card stopped on a rung. */
function stopped(rung: Record<string, unknown>, more: Record<string, unknown> = {}): QueueCard {
  return {
    title: TITLE, kind: "movie", ids: { tmdb: 9001 }, poster: null, journeyId: "journey-1", acquisitionId: 7,
    ladder: [{ rung: "requested", state: "done", at: 10 }, { state: "blocked", at: 20, ...rung }], ...more,
  } as unknown as QueueCard;
}

const markup = (card: QueueCard) => mediumCardMarkup(card as unknown as MediumCard, { list: "stopped" });
const words = (card: QueueCard) => markup(card).replace(/<[^>]*>/g, " ").replace(/[ \n]+/g, " ");

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a stop the engine lifts alone", () => {
  const WAITS = [
    { rung: "arrived", reason: "ratio_below_threshold", minimumRatio: 1, ratio: 0.4 },
    { rung: "arrived", reason: "insufficient_space" },
    { rung: "arrived", reason: "client_unreachable" },
    { rung: "identified", reason: "provider_unreachable", provider: "tmdb" },
    { rung: "shelved", reason: "library_full", size: 8 * GIB },
    { rung: "shelved", reason: "content_missing", disk: "disk_b", diskState: "absent" },
    { rung: "verified", reason: "plex_unreachable" },
  ];

  it.each(WAITS)("is never red: $reason", (rung) => {
    expect(markup(stopped({ ...rung, resumes: "auto" }))).not.toMatch(/danger|blocked/);
  });

  it.each(WAITS)("offers no identification to settle: $reason", (rung) => {
    const card = stopped({ ...rung, resumes: "auto" });
    held.blocked = [card];
    const queue = { takeable: [], inFlight: [], blocked: [card], arrivals: [] };
    const facts = followFacts({ title: TITLE, own: () => true }, {
      held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
        : JSON.stringify(key).includes("membership") ? { inLibrary: false }
        : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
    });
    expect(facts?.toResolve).toBe(false);
    expect(Object.keys(primaryAction(facts!)?.target ?? {})).not.toContain("resolution");
  });
});

describe("the other stops", () => {
  it("a choice of identity waits for an answer, and is not red", () => {
    expect(markup(stopped({ rung: "identified", reason: "identity_pending", resumes: "hand" }))).not.toMatch(/danger|blocked/);
  });

  it("a step that failed is red", () => {
    const card = stopped({ rung: "identified", reason: "step_error", resumes: "hand" }, { failedStep: "scrape" });
    expect(markup(card)).toMatch(/danger/);
  });

  it("a provider is named as the settings name it", () => {
    expect(words(stopped({ rung: "identified", reason: "provider_unreachable", provider: "tmdb", resumes: "auto" })))
      .toContain("TMDB ne répond pas");
  });

  it("the one disk that lacks the room is named, never said to be all of them", () => {
    const said = words(stopped({ rung: "shelved", reason: "library_full", size: 8 * GIB, disk: "disk_b", resumes: "auto" }));
    expect(said).toContain("disk_b");
    expect(said).not.toContain("Aucun disque");
    expect(words(stopped({ rung: "shelved", reason: "library_full", size: 8 * GIB, resumes: "auto" }))).toContain("Aucun disque");
  });

  it("a Plex check that failed names itself, and its cause where there is one", () => {
    const failed = { rung: "verified", reason: "step_error", resumes: "hand" };
    expect(words(stopped(failed))).toContain(i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.plex") }));
    expect(words(stopped(failed, { failedReason: { code: "step.nfo_no_id", params: { name: TITLE } } })))
      .toContain(i18next.t("reasons.short.step.nfo_no_id.unknown"));
  });

  it.each([
    ["ingest", "step.ingest.torrent_not_completed", {}],
    ["ingest", "step.ingest.no_torrent_client", {}],
    ["scrape", "step.scrape.key_refused", { provider: "tmdb" }],
    ["scrape", "step.scrape.question_unwritten", {}],
  ])("a failed %s says in a few words that it is %s", (failedStep, code, params) => {
    const short = `reasons.short.${code}.unknown`;
    expect(i18next.exists(short)).toBe(true);
    const said = words(stopped({ rung: "identified", reason: "step_error", resumes: "hand" }, { failedStep, failedReason: { code, params } }));
    expect(said).toContain(i18next.t(short, { providerSaid: "TMDB" }));
  });
});
