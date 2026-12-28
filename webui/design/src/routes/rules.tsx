// One address, one file: the account's follow rules, a screen over the acquisition page.
import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { gatedScreen } from "../app/screen-gate";
import { RulesScreen } from "../features/follow-rules/rules-screen";

export const rulesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/acquisition/rules",
  component: gatedScreen(() => "acq", RulesScreen, ["acquisition.request"]),
});
