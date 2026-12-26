// One address, one file: the ranking editor, a screen under the settings page.
import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { RankingScreen } from "../features/settings/ranking-screen";
import { gatedScreen } from "../app/screen-gate";

export const rankingRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/settings/ranking",
  // THE RANKING IS A SETTING: held to the right the settings page asks.
  component: gatedScreen(() => "cfg", RankingScreen),
});
