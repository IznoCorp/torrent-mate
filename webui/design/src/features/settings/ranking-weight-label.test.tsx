// The box of a criterion's weight says what it holds (preprod reading, 2026-12-27): « 4 » alone beside a criterion's name
// said neither that it is a weight nor that it can be typed. Its accessible name was there; no sighted reader saw it.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { RankingScreen, rankingFileKey } from "./ranking-screen";

// THE SERVER-RENDERED PASS has no snapshot to subscribe to: the version stands still.
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ phase: "loaded", scen: "" }), useStoreContent: () => 0 }));

it("draws « Poids » beside each weight's box, tied to it", async () => {
  await i18next.changeLanguage("fr");
  const client = new QueryClient();
  client.setQueryData(rankingFileKey, {
    name: "ranking.json5", digest: "d",
    values: { ranking: { criteria: [{ field: "resolution", weight: 4, values: { "2160p": 8 } }] } },
  });
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(RankingScreen)));

  expect(html).toMatch(/<label[^>]*><span data-part="ranking\/weight-label">Poids<\/span><input[^>]*data-part="ranking\/weight"/);
});
