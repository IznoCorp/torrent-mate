// One address, one file: a follow rule's creation page, a screen over the acquisition page.
import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { gatedScreen } from "../app/screen-gate";
import { RuleCreateScreen } from "../features/follow-rules/rule-create-screen";

export const ruleCreateRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/acquisition/rules/new",
  component: gatedScreen(() => "acq", RuleCreateScreen, ["acquisition.follow"]),
});
