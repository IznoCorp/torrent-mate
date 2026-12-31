// The box of a criterion's weight says what it holds (preprod reading, 2026-12-27): « 4 » alone beside a criterion's name
// said neither that it is a weight nor that it can be typed. Its accessible name was there; no sighted reader saw it.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { keepDraft } from "../../lib/screen-draft";
import { RankingScreen } from "./ranking-screen";
import { RANKING_FILE_KEY } from "../../lib/query-keys";

// THE SERVER-RENDERED PASS has no snapshot to subscribe to: the version stands still.
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ phase: "loaded", scen: "" }), useStoreContent: () => 0 }));

it("draws « Poids » beside each weight's box, tied to it", async () => {
  await i18next.changeLanguage("fr");
  const client = new QueryClient();
  client.setQueryData(RANKING_FILE_KEY, {
    name: "ranking.json5", digest: "d",
    values: { ranking: { criteria: [{ field: "resolution", weight: 4, values: { "2160p": 8 } }] } },
  });
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(RankingScreen)));

  expect(html).toMatch(/<label[^>]*><span data-part="ranking\/weight-label">Poids<\/span><input[^>]*data-part="ranking\/weight"/);
});

it("says a weight that cannot be read, where it is typed", async () => {
  await i18next.changeLanguage("fr");
  const client = new QueryClient();
  client.setQueryData(RANKING_FILE_KEY, {
    name: "ranking.json5", digest: "d",
    values: { ranking: { criteria: [{ field: "resolution", weight: 4, values: {} }, { field: "codec", weight: 2, values: {} }] } },
  });
  const draw = () => renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(RankingScreen)));
  expect(draw()).not.toContain('data-part="ranking/weight-refused"');

  // The browser answers an empty value for « 1e » as for an emptied box: the screen holds that text.
  keepDraft("/settings/ranking", { resolution: "" });
  const html = draw();

  expect(html.split('data-part="ranking/weight-refused"')).toHaveLength(2);
  expect(html).toContain(i18next.t("screens.ranking.weightRefused").replace(/'/g, "&#x27;"));
});

it("says the score of the trackers the application has, not of one taken out", async () => {
  await i18next.changeLanguage("fr");
  const client = new QueryClient();
  client.setQueryData(RANKING_FILE_KEY, {
    name: "ranking.json5", digest: "d",
    values: { ranking: { criteria: [
      { field: "provider", weight: 1, values: { kept: 12, gone: 10 } }, { field: "source", weight: 1, values: { gone: 3 } },
    ] } },
  });
  const said = () => [...renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(RankingScreen)))
    .matchAll(/data-part="ranking\/scoring">([^<]*)</g)].map(([, words]) => words);
  // THE TRACKERS UNREAD, nothing is known taken out.
  expect(said()).toEqual(["kept 12 · gone 10", "gone 3"]);

  client.setQueryData(["/api/v1/trackers"], [{ name: "kept" }]);
  expect(said()).toEqual(["kept 12", "gone 3"]);
});

it("says the size gives no point, and lists no criterion of it an older file still holds", async () => {
  await i18next.changeLanguage("fr");
  const client = new QueryClient();
  client.setQueryData(RANKING_FILE_KEY, {
    name: "ranking.json5", digest: "d",
    values: { ranking: { criteria: [
      { field: "codec", weight: 3, values: { x265: 10 } }, { field: "size", weight: 1, thresholds: [{ at: "1GB", score: 5 }] },
    ] } },
  });
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(RankingScreen)));

  expect([...html.matchAll(/data-field="([^"]*)"/g)].map(([, field]) => field)).toEqual(["codec"]);
  expect(html).toContain('data-part="ranking/lightest-first"');
});
