// The library's checks: a list with a result for one, never run for the others.
//
// Every title and id is invented.
import type { Schemas } from "../../lib/contract-schemas";
import { refused, type MockRoute } from "../router";
import { GET, route } from "./shared";

/** The checks the layer lists. */
const CHECKS: Schemas["MaintenanceCheck"][] = [
  { check: "poster_present", checkedAt: 1_780_000_000, findings: 1, unread: 0, running: false },
  { check: "video_present", checkedAt: 1_780_000_000, findings: 0, unread: 0, running: false },
  { check: "nfo_present", checkedAt: null, findings: 0, unread: 0, running: false },
];

/** What the one check that found something holds. */
const MEDIA: Schemas["MaintenanceCheckReport"]["media"] = [
  { title: "The Amber Tide", year: 2019, kind: "movie", ref: { provider: "tmdb", providerId: "7700001" } },
];

/** Every route this subject answers. */
export function checkRoutes(): MockRoute[] {
  return [
    route("readMaintenanceChecks", GET, "/maintenance/checks", () => CHECKS),
    route("readMaintenanceCheck", GET, "/maintenance/checks/{check}", (request) => {
      const state = CHECKS.find((one) => one.check === request.parameters.check);
      if (state === undefined) return refused(404, "No check carries that name.", "maintenance.action_unknown");
      return { ...state, media: state.findings > 0 ? MEDIA : [] };
    }),
  ];
}
