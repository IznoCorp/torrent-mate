// « Vérifier maintenant »'s line says what the check found, and when (row 536 D17, D18).
//
// THE LINE WAS A CLAIM THE RUN DID NOT MAKE. A check that found 196 episodes already owned and enqueued none
// read « 196 détectés », because the server's `detected` counts everything it considered, owned included; and
// once the operator had launched one the date it ran at was dropped. Each case below is the line a seen screen
// did not say, over the counts the dev run recorded (`enqueued 0, skipped_owned 196`).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const STARTED = "2026-12-21T16:47:26+00:00";
const OWNED = { detected: 196, enqueued: 0, skipped_owned: 196, skipped_dup: 0, skipped_covered: 0, resurrected: 0 };
const NEW = { detected: 199, enqueued: 3, skipped_owned: 196, skipped_dup: 0, skipped_covered: 0, resurrected: 0 };

const held = vi.hoisted(() => ({
  launched: undefined as { runUid?: string; failed?: boolean } | undefined,
  run: undefined as object | undefined,
  history: undefined as object | undefined,
}));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) => {
    const [address] = options.queryKey;
    // The run's own key is the history's with its identifier after it.
    const data = address === "veille/launched" ? held.launched
      : options.queryKey.length > 1 ? held.run : held.history;
    return { data, isError: false, isPending: false, isFetching: false, error: null, refetch: vi.fn() };
  },
}));

/** A detection run, as the history answers it. */
const detection = (counts: object, extra: object = {}) => ({
  runUid: "r", trigger: "web", dryRun: false, startedAt: STARTED, endedAt: STARTED, outcome: "success",
  durationS: 3, kind: "maintenance", command: "follow-detect", steps: [{ name: "follow-detect", status: "success", counts }],
  ...extra,
});

/** The visible text of the block, in French. */
async function block(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { WatchBlock } = await import("./watch");
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(WatchBlock)));
  return html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

describe("the veille's line", () => {
  it("says nothing new and how many were already owned, at rest, never « détectés »", async () => {
    held.launched = undefined;
    held.run = undefined;
    held.history = { runs: [detection(OWNED)], total: 1, degraded: false };
    const text = await block();
    expect(text).toContain("Rien de nouveau, 196 déjà possédés"); // french-ok: the rendered line
    expect(text).not.toContain("196 détectés"); // french-ok: the rendered line
  });

  it("keeps the date of the check once the operator's own has ended", async () => {
    held.launched = { runUid: "r" };
    held.run = detection(OWNED);
    held.history = { runs: [detection(OWNED)], total: 1, degraded: false };
    const text = await block();
    expect(text).toContain("Dernière vérification"); // french-ok: the rendered line
    expect(text).toContain("Rien de nouveau, 196 déjà possédés"); // french-ok: the rendered line
  });

  it("counts what is new, and only that, when the check enqueued something", async () => {
    held.launched = { runUid: "r" };
    held.run = detection(NEW);
    held.history = { runs: [detection(NEW)], total: 1, degraded: false };
    const text = await block();
    expect(text).toContain("3 nouveaux films ou épisodes à chercher"); // french-ok: the rendered line
    expect(text).not.toContain("199"); // french-ok: the rendered line
  });

  it("still reads a run that recorded only `detected`, as before", async () => {
    held.launched = undefined;
    held.run = undefined;
    held.history = { runs: [detection({ detected: 2 })], total: 1, degraded: false };
    expect(await block()).toContain("2 nouveaux films ou épisodes à chercher"); // french-ok: the rendered line
  });

  it("says a run still waiting for the supervisor waits, and is no error", async () => {
    held.launched = { runUid: "r" };
    held.run = detection({}, { outcome: "queued", endedAt: null, durationS: null, steps: [] });
    held.history = { runs: [], total: 0, degraded: false };
    const text = await block();
    expect(text).toContain("En attente"); // french-ok: the rendered line
    expect(text).not.toContain("n'a pas pu"); // french-ok: the rendered line
  });
});
