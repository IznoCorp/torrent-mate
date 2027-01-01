// A card stopped on a failed step says the step's own reason, and offers the way out its cause allows (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. The tab is rendered over cards served as the server serves them. Before row 949 the
// card said « L'étape … a échoué. » whatever the step had said: the first case reads the reason's own short cause and
// goes red on it. THE CARD SAYS THE STEP AND A SHORT CAUSE, NEVER A WHOLE SENTENCE (the whole sentence with its way out
// is the panels' and the run page's): a reason with a short form in the catalogue takes it; any other reason, known to
// the catalogue or not, leaves the step's own sentence alone (a whole sentence is the 300-character card R47 refused).
// Mutant C2: the card puts a known reason's whole sentence back when it has no short form → « says the step alone for a
// known reason with no short form » falls. Every card keeps two acts, « Relancer » and « Abandonner »: the rescrape of
// a folder to file whose own NFO names no id is its panel's, under the whole sentence (a third act made the card
// taller than R47 allows its poster).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { todoActsMarkup } from "./acts-markup.test-support";
import { failureInWords } from "../../lib/reasons";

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
  return renderToStaticMarkup(createElement(TodoTab)) + await todoActsMarkup([one]);
}

/** The text of a markup, tags and entities gone. */
const textOf = (markup: string): string =>
  markup.replace(/<[^>]*>/g, " ").replace(/&#x27;|&#39;/g, "'").replace(/&quot;/g, '"').replace(/[ \n]+/g, " ");

/**
 * The opening tags of the « Re-scraper ce passage » acts in a markup: the elements that CARRY the attribute.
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

  it.each([
    ["step.dispatch.merge_landing_kept", { name: TITLE, path: "/disk/Dune" }],
    ["step.scrape.repaired", { name: TITLE }],
  ])("says the step alone for a known reason with no short form: %s", async (code, params) => {
    const text = textOf(await drawn(card({ code, params }, "tunnel-1")));
    expect(text).toContain(i18next.t("surfaces.card.failedStep", { step: i18next.t("screens.run.step.dispatch") }));
    // The whole sentence is the panels' and the run page's, never the card's.
    expect(text).not.toContain(i18next.t(`reasons.${code}`, { ...params }).replace(/\.$/, "").slice(0, 40));
    expect(text).not.toContain("{{");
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

// A CORRECTION REFUSED FOR A NAME TAKEN names the folder in the way: « L'étape … a échoué » alone left nothing to do.
describe("a card whose correction another library folder's name refused", () => {
  const reason = { code: "step.scrape.library_folder_taken" as const, params: { folder: "Heat (1995)" } };

  it("says the run page's whole sentence, the folder named, on the card and on the panels", async () => {
    const sentence = i18next.t("screens.run.errors.library_folder_taken", { lng: "fr", folder: "Heat (1995)" });
    const text = textOf(await drawn({ ...card(reason, "tunnel-1"), failedStep: "scrape" } as QueueCard));
    expect(text).toContain(textOf(sentence));
    expect(failureInWords("scrape", reason)).toBe(sentence);
  });
});

// ARCHIVES LEFT: the card said « aucune archive restante » at the verification, with neither their names nor why.
describe("a card whose clean left archives", () => {
  const damaged = { name: "film.rar", errorClass: "BadRarFile", cause: "damaged" };

  it.each([
    ["extract_failed", damaged, i18next.t("reasons.archiveCause.damaged", { lng: "fr" })],
    ["extract_failed", { ...damaged, cause: "from_a_newer_server" }, i18next.t("reasons.archiveCause.unknown", { lng: "fr" })],
    ["extract_incomplete", { name: "film.rar", files: "Film.mkv" }, "Film.mkv"],
    ["extract_renamed", { name: "film.rar", file: "Film (1995).mkv" }, "Film (1995).mkv"],
    ["extract_partly", { name: "film.rar", out: "E03.mkv", file: "E02.mkv" }, "E02.mkv"],
    ["extract_no_video", { name: "film.rar" }, ""],
    ["archives_left", { name: "film.rar" }, ""],
  ])("names them and says why, on the card and on the panels: %s", async (code, params, why) => {
    const reason = { code: `step.clean.${code}`, params } as never;
    const text = textOf(await drawn({ ...card(reason, "tunnel-1"), failedStep: "clean" } as QueueCard));
    expect(text).toContain("film.rar");
    expect(text).toContain(textOf(why));
    expect(text).not.toContain("{{");
    expect(textOf(failureInWords("clean", reason))).toContain("film.rar");
  });
});

describe("the acts of a card stopped on a dispatch that said why", () => {
  it.each(["old_style_nfo", "no_id", "unreadable", "staged_no_id", "no_common_provider"])(
    "are « Relancer » and « Abandonner » only, for the cause %s: « Re-scraper ce passage » is the panel's", async (cause) => {
      const markup = await drawn(card({ code: UNVERIFIED, params: { name: TITLE, cause } }, "tunnel-1"));
      expect(rescrapeFeet(markup)).toHaveLength(0);
      expect(markup).toContain("data-journey-requeue");
      expect(markup).toContain("data-journey-abandon");
      expect(textOf(markup)).not.toContain(i18next.t("panels.journey.rescrape"));
    });

  it("are the same for a reason served with no cause", async () => {
    const markup = await drawn(card({ code: UNVERIFIED, params: { name: TITLE } }, "tunnel-1"));
    expect(rescrapeFeet(markup)).toHaveLength(0);
    expect(markup).toContain("data-journey-requeue");
  });
});

// A FILM THE SORTER PARKED AND THAT IS STILL BESIDE ITS PLACE (row 694) is served as a card no tunnel carries,
// stopped at the sort with its own reason. No screen said it before: the folder is hidden and every staging reader
// skips it. The card says the short cause; its ONE act is « Abandonner », carrying the parked folder's own staged
// medium (the quarantine keeps the copy). « Relancer » has no tunnel to relaunch and is not offered.
describe("a film the sorter parked, served with no tunnel", () => {
  const PARKED = "step.sort.parked_left";
  const parked = (): QueueCard => ({
    title: TITLE, kind: "movie", ids: {}, poster: null,
    journeyId: null, acquisitionId: null, mediaId: "media-parked", failedStep: "sort",
    failedReason: { code: PARKED, params: { name: TITLE, path: "/staging/001-MOVIES/.tmp_sort_old_Dune (2021)" } },
    ladder: [{ rung: "filed", state: "blocked", reason: "step_error", resumes: "hand", at: null }],
  } as unknown as QueueCard);

  it("says the sort and the short cause, never the path", async () => {
    const text = textOf(await drawn(parked()));
    expect(i18next.exists(`reasons.short.${PARKED}.unknown`)).toBe(true);
    expect(text).toContain(i18next.t("surfaces.card.failedStepShort", {
      step: i18next.t("screens.run.step.sort"), reason: i18next.t(`reasons.short.${PARKED}.unknown`),
    }));
    expect(text).not.toContain(".tmp_sort_old_");
    expect(text).not.toContain("{{");
  });

  it("offers « Abandonner » on the parked folder's own medium, and no « Relancer »", async () => {
    const markup = await drawn(parked());
    expect(markup).toContain("data-journey-abandon");
    expect(markup).toContain('data-staged-medium="media-parked"');
    expect(markup).not.toContain("data-journey-requeue");
  });

  it("has its whole sentence in both catalogues, naming the folder and the way out", async () => {
    for (const language of ["fr", "en"]) {
      await i18next.changeLanguage(language);
      const said = i18next.t(`reasons.${PARKED}`, { name: TITLE, path: "/staging/x" });
      expect(said).toContain(TITLE);
      expect(said).toContain("/staging/x");
      expect(said).toContain(i18next.t("screens.acquisition.abandonFoot"));
    }
    await i18next.changeLanguage("fr");
  });
});
