// A film no source dates is dated from its card: the act that asks its year, the field, and what sending it says.
//
// WHAT MAKES THIS NON-VACUOUS. The sheet's blocks and the tab's feet are read over a served card: relaunched as it was,
// the film was refused for ever, and no act of the application could date it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import type { Action, PanelCache } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, element?: HTMLElement) => Promise<void> | void>(),
  toasts: [] as string[],
  sent: [] as unknown[],
  typed: "",
  rights: true,
  refusal: null as unknown,
  held: false,
}));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: { redraw: () => undefined }, screens: undefined, redraw: () => undefined,
  toast: { show: ({ message }: { message: string }) => world.toasts.push(message) },
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));
vi.mock("../../lib/account", async (original) => ({
  ...(await original<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => world.rights, holdsAny: () => world.rights, id: "account-1" }),
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (subject: string, element?: HTMLElement) => Promise<void>) => world.verbs.set(name, run),
}));
vi.mock("../../lib/query-client", async (original) => {
  const real = await original<typeof import("../../lib/query-client")>();
  return { ...real, send: async (method: string, address: string, body: unknown) => {
    world.sent.push([method, address, body]);
    if (world.held) return real.HELD;
    if (world.refusal !== null) throw world.refusal;
    return { queued: false, runUid: "run-1" };
  } };
});
vi.mock("./journey-reblock", () => ({ watchForReblock: () => undefined }));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");
const { secondaryActions } = await import("./follow-actions");
const { installJourneyVerbs } = await import("./journey-verbs");
const { filmYearOf, lastFilmYear } = await import("../../lib/film-year");

const TITLE = "An Invented Title";
const UNDATED = { code: "step.verify.blocked", params: { name: TITLE, checks: ["nfo_valid"], missing: "year" } };
const CARD = {
  title: TITLE, acquisitionId: "acquisition-41", journeyId: "journey-41", mediaId: "medium-41", ids: { tmdb: 41 },
  kind: "movie", poster: null, failedStep: "verify", failedReason: UNDATED,
  ladder: [{ rung: "identified", state: "blocked", at: 1790000000, reason: "step_error", resumes: "hand" }],
} as unknown as QueueCard;

/** The blocks of the journey's sheet over the card. */
function blocksOver(card: Record<string, unknown> = {}) {
  const served = { ...CARD, ...card };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      if (String(key[0]) === "/api/v1/acquisition/journeys") return served.ladder as Result;
      if (String(key[0]) === "/api/v1/acquisition/to-handle") return { arrivals: [], inFlight: [], blocked: [served], takeable: [] } as Result;
      return undefined;
    },
  };
  return (producerFor("ladder")!(String(served.acquisitionId ?? served.journeyId), cache)?.blocs ?? []).flatMap((block) => (block == null ? [] : [block]));
}

/** The verbs the sheet offers. */
function verbsOver(card?: Record<string, unknown>): string[] {
  const block = blocksOver(card).find((one) => one.type === "actions") as unknown as { actions: (Action | null)[] };
  return block.actions.flatMap((act) => Object.keys(act?.target ?? {}).slice(0, 1));
}

/** Types a year and sends it, as the panel's act does. */
async function sendTyped(typed: string): Promise<void> {
  world.typed = typed;
  vi.stubGlobal("CSS", { escape: (value: string) => value });
  vi.stubGlobal("document", { querySelector: () => ({ value: world.typed }) });
  await world.verbs.get("journey-year")?.(TITLE, { dataset: { journeyId: "journey-41" } } as unknown as HTMLElement);
  vi.unstubAllGlobals();
}

beforeEach(async () => {
  world.toasts.length = 0;
  world.sent.length = 0;
  world.rights = true;
  world.refusal = null;
  world.held = false;
  await i18next.changeLanguage("fr");
  installJourneyVerbs({ refetchQueries: async () => undefined } as never);
});

describe("the journey of a film no source dates", () => {
  it("asks its year, and sends it in place of the relaunch that would be refused again", () => {
    expect(blocksOver()).toContainEqual({ type: "filmYear", journeyId: "journey-41" });
    expect(verbsOver()).toContain("journey-year");
    expect(verbsOver()).not.toContain("journey-requeue");
  });

  it("asks nothing of a film refused for another cause, which is relaunched", () => {
    const card = { failedReason: { ...UNDATED, params: { name: TITLE, checks: ["video_present"] } } };
    expect(blocksOver(card).some((block) => block.type === "filmYear")).toBe(false);
    expect(verbsOver(card)).toContain("journey-requeue");
  });

  it("offers to correct the year typed before, beside the relaunch, while the film is here and nobody is on it", () => {
    const card = { failedStep: "dispatch", failedReason: undefined, typedYear: 2091 };
    expect(blocksOver(card)).toContainEqual({ type: "filmYear", journeyId: "journey-41", typed: 2091 });
    expect(verbsOver(card)).toEqual(expect.arrayContaining(["journey-requeue", "journey-year"]));
    // Once a worker is on it the server serves no such year, and nothing offers to change it.
    expect(verbsOver({ ...card, typedYear: undefined })).not.toContain("journey-year");
  });

  it("names the door of the card's own panel by the year it corrects, sheet or not, for whoever may", () => {
    const facts = { follow: { title: TITLE }, tunnelError: true, journeyId: "journey-41", journey: "acquisition-41", typedYear: true };
    const door = (more: object) => secondaryActions({ ...facts, ...more } as unknown as FollowFacts)
      .find((one) => one?.target?.journey === "acquisition-41")?.text;
    expect(door({})).toBe(i18next.t("panels.journey.yearCorrect"));
    expect(door({ typedYear: false })).toBeUndefined();
    world.rights = false;
    expect(door({ hasSheet: true })).toBe(i18next.t("panels.follow.seeJourney"));
  });

  it("offers a journey whose folder is not found its own way out, which needs no folder", () => {
    const lost = { failedReason: { code: "step.folder_lost", params: { name: TITLE } }, mediaId: null };
    expect(verbsOver(lost)).toContain("lost-abandon");
    expect(verbsOver({ ...lost, failedReason: { code: "step.verify.blocked", params: {} } })).not.toContain("lost-abandon");
    const facts = { follow: { title: TITLE }, tunnelError: true, errorMedium: null, closure: null, journeyId: "journey-41", abandonedInPlace: true };
    expect(secondaryActions(facts as unknown as FollowFacts).some((one) => one?.target?.["lost-abandon"] === TITLE)).toBe(true);
  });

  it("offers a journey held before its copy its own way out: nothing of it is in the staging", () => {
    const params = { name: TITLE, file: "film.mkv" };
    const cut = { failedStep: "arrived", failedReason: { code: "step.ingest.size_differs", params }, mediaId: null, acquisitionId: "wanted-7" };
    expect(verbsOver(cut)).toContain("lost-abandon");
    expect(verbsOver(cut)).not.toContain("journey-abandon");
  });

  it("offers what is neither a film nor a show its journey's end alone, which moves nothing on the disk", () => {
    const params = { name: "Rally Masters", directory: "098-AUTRES", movies: "001-MOVIES", shows: "002-TVSHOWS" };
    const game = { failedReason: { code: "step.not_a_medium", params }, mediaId: "other-1", acquisitionId: null };
    expect(verbsOver(game)).toContain("lost-abandon");
    expect(verbsOver(game)).not.toContain("journey-abandon");
    // A RELEASE A REQUEST BROUGHT is set aside with its folder: another is searched.
    expect(verbsOver({ ...game, acquisitionId: "wanted-7" })).toContain("journey-abandon");
    expect(verbsOver({ ...game, acquisitionId: "wanted-7" })).not.toContain("lost-abandon");
  });

  it("draws no field for an account that may not send it", () => {
    world.rights = false;
    expect(blocksOver().some((block) => block.type === "filmYear")).toBe(false);
  });
});

describe("the year typed", () => {
  it("is sent on the card's own journey, and said taken", async () => {
    await sendTyped(" 2019 ");
    expect(world.sent).toEqual([["POST", "/api/v1/acquisition/journeys/journey-41/year", { year: 2019 }]]);
    expect(world.toasts).toEqual([i18next.t("verbs.journey.yearAsked")]);
  });

  it.each(["", "19", "1887", "20x9", "99999"])("is refused before anything leaves when no film can have it: « %s »", async (typed) => {
    await sendTyped(typed);
    expect(world.sent).toEqual([]);
    expect(world.toasts).toEqual([i18next.t("verbs.journey.yearInvalid", { first: 1888, last: lastFilmYear() })]);
  });

  it("is said asked, never kept, while nothing reached the server", async () => {
    world.held = true;
    await sendTyped("2019");
    expect(world.toasts).toEqual(["Enregistrement de l'année demandé — en attente du réseau."]); // french-ok: the catalogue's own words
  });

  it("says why the server refused it", async () => {
    world.refusal = { status: 409, title: "", detail: "", code: "journey.year_not_awaited" };
    await sendTyped("2019");
    expect(world.toasts).toEqual([i18next.t("refusals.journey.year_not_awaited")]);
  });

  it("goes from 1888 to next year", () => {
    expect([filmYearOf("1888"), filmYearOf(String(lastFilmYear())), filmYearOf(String(lastFilmYear() + 1))]).toEqual([1888, lastFilmYear(), null]);
  });
});
