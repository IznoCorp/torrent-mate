// A card stopped on a failed step says the step's own reason, and offers the way out its cause allows (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. The tab is rendered over cards served as the server serves them. Before row 949 the
// card said « L'étape … a échoué. » whatever the step had said: the first case reads the reason's own short cause and
// goes red on it. THE CARD SAYS THE STEP AND A SHORT CAUSE (the whole sentence with its way out is the run page's):
// a reason with a short form in the catalogue takes it; any other reason is worded whole from the catalogue by its
// code (so a code a later row adds draws with no change here), and a code the catalogue lacks keeps today's sentence. « Re-scraper ce passage » is offered for
// a folder to file whose own NFO names no id, on its card's own journey, and for no other cause.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";

const held = vi.hoisted(() => ({ blocked: [] as unknown[] }));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return {
    STAGED_MEDIUM: real.STAGED_MEDIUM,
    carriedMedium: real.carriedMedium,
    queueKey: (scenario: string) => ["queue", scenario],
    queueNow: () => ({ takeable: [], blocked: [], stuck: [] }),
    useStaging: () => ({ data: { stuck: [], moving: [], settled: [] } }),
    useAcquisitionQueue: () => ({
      data: { takeable: [], inFlight: [], blocked: held.blocked, arrivals: [] }, isError: false,
    }),
  };
});
vi.mock("./resumed", () => ({ useResumedMessage: () => undefined }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTriggerOff: () => null,
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("./todo-pills", () => ({
  TODO_SEARCH_KEY: "todoSearch", TodoPills: () => null,
  todoFilterInForce: () => "all", todoSortInForce: () => "urgency",
}));

const TITLE = "Dune (2021)";

/** A card stopped on a dispatch that said why, as the server serves it. */
function card(reason: { code: string; params: Record<string, string> } | undefined, journeyId: string | null): QueueCard {
  return {
    title: TITLE, kind: "movie", ids: { tmdb: 438631 }, poster: null,
    journeyId, acquisitionId: null, mediaId: "media-1", failedStep: "dispatch",
    ...(reason === undefined ? {} : { failedReason: reason }),
    ladder: [{ rung: "filed", state: "blocked", reason: "step_error", at: null }],
  } as unknown as QueueCard;
}

const UNVERIFIED = "step.dispatch.identity_unverified";

/**
 * The tab drawn over one card.
 *
 * @param one The card.
 * @returns The tab's markup, in French.
 */
async function drawn(one: QueueCard): Promise<string> {
  held.blocked = [one];
  const { TodoTab } = await import("./todo-tab");
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(TodoTab));
}

/** The text of a markup, tags and entities gone. */
const textOf = (markup: string): string =>
  markup.replace(/<[^>]*>/g, " ").replace(/&#x27;|&#39;/g, "'").replace(/&quot;/g, '"').replace(/\s+/g, " ");

/**
 * The opening tags of the « Re-scraper ce passage » feet in a markup: the elements that CARRY the attribute. A class
 * that merely names it (the foot row's `[&>[data-journey-rescrape]]:order-last`) is no foot.
 */
const rescrapeFeet = (markup: string): string[] => markup.match(/<[a-z][^>]*\sdata-journey-rescrape(?=[=\s/>])[^>]*>/g) ?? [];

describe("a card stopped on a dispatch that said why", () => {
  it.each(["old_style_nfo", "no_id", "unreadable", "staged_no_id", "no_common_provider"])(
    "says the step and the SHORT cause %s, never the whole sentence", async (cause) => {
      const text = textOf(await drawn(card({ code: UNVERIFIED, params: { name: TITLE, cause } }, "tunnel-1")));
      const short = i18next.t(`reasons.short.step.dispatch.identity_unverified.${cause}`);
      expect(text).toContain(i18next.t("surfaces.card.failedStepShort", {
        step: i18next.t("screens.run.step.dispatch"), reason: short,
      }));
      // THE WHOLE SENTENCE, ITS NAME AND ITS WAY OUT ARE THE RUN PAGE'S: the card repeats none of them.
      expect(text).not.toContain(i18next.t(`reasons.identityCause.${cause}`));
      expect(text).not.toContain(i18next.t("reasons.step.dispatch.identity_unverified", { name: TITLE, causeSaid: "" }).trim());
      expect(text).not.toContain("{{");
    });

  it("says the plain short fact for a reason served with no cause, never a placeholder", async () => {
    const text = textOf(await drawn(card({ code: UNVERIFIED, params: { name: TITLE } }, "tunnel-1")));
    expect(text).toContain(i18next.t("surfaces.card.failedStepShort", {
      step: i18next.t("screens.run.step.dispatch"),
      reason: i18next.t("reasons.short.step.dispatch.identity_unverified.unknown"),
    }));
    expect(text).not.toContain("{{");
  });

  it("words any served reason from the catalogue by its code, whatever the step", async () => {
    const text = textOf(await drawn(card({ code: "step.scrape.repaired", params: { name: TITLE } }, "tunnel-1")));
    expect(text).toContain(i18next.t("reasons.step.scrape.repaired", { name: TITLE }).replace(/\.$/, ""));
  });

  it("keeps the step's own sentence for a code the catalogue has no words for", async () => {
    const text = textOf(await drawn(card({ code: "step.dispatch.no_such_code", params: { name: TITLE } }, "tunnel-1")));
    expect(text).toContain(i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.dispatch") }));
    expect(text).not.toContain("no_such_code");
  });

  it("keeps the step's own sentence for a card whose step said nothing", async () => {
    const text = textOf(await drawn(card(undefined, "tunnel-1")));
    expect(text).toContain(i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.dispatch") }));
  });
});

describe("the foot « Re-scraper ce passage » of a card stopped on a dispatch", () => {
  it("is offered for a folder to file whose NFO names no id, on the card's own journey", async () => {
    const markup = await drawn(card({ code: UNVERIFIED, params: { name: TITLE, cause: "staged_no_id" } }, "tunnel-1"));
    expect(markup).toContain(i18next.t("panels.journey.rescrape"));
    const feet = rescrapeFeet(markup);
    expect(feet).toHaveLength(1);
    expect(feet[0]).toContain('data-journey-id="tunnel-1"');
  });

  it.each(["old_style_nfo", "no_id", "unreadable", "no_common_provider"])("is not offered for the cause %s", async (cause) => {
    const markup = await drawn(card({ code: UNVERIFIED, params: { name: TITLE, cause } }, "tunnel-1"));
    expect(rescrapeFeet(markup)).toHaveLength(0);
  });

  it("is not offered for a reason served with no cause, which claims no way out", async () => {
    const markup = await drawn(card({ code: UNVERIFIED, params: { name: TITLE } }, "tunnel-1"));
    expect(rescrapeFeet(markup)).toHaveLength(0);
  });

  it("is not offered on a card no tunnel carries yet", async () => {
    const markup = await drawn(card({ code: UNVERIFIED, params: { name: TITLE, cause: "staged_no_id" } }, null));
    expect(rescrapeFeet(markup)).toHaveLength(0);
  });
});
