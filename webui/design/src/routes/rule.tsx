// One address, one file: one follow rule, a screen over the acquisition page.
import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { gatedScreen } from "../app/screen-gate";
import { RuleScreen } from "../features/follow-rules/rule-screen";

export const ruleRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/acquisition/rules/$ruleId",
  component: gatedScreen(() => "acq", RuleScreen, ["acquisition.request"]),
});
