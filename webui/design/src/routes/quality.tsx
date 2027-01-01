// One address, one file.
//
// A route is THIN: it names its path and composes what renders there. Anything
// it would otherwise decide belongs to the feature it renders. The six of them
// lived inside the shell, which is how a file that boots the application also
// came to hold the address table.
//
// The parent is imported from `app/root-route`, never from the shell: the
// shell imports the assembled tree, so a route reaching back into it would
// close a cycle.

import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { useParams } from "@tanstack/react-router";
import { QualityScreen, type NextSearchSaid } from "../features/releases/quality-screen";
import { nextSearchSentence } from "../features/acquisition/follow-vocabulary";
import { useGrabNextSearch } from "../features/acquisition/queries";
import { gatedScreen } from "../app/screen-gate";
import { mediaSearch, type MediaKind } from "../lib/held-identity";

// The address of the profile that holds for every follow: a setting, where a follow's own is an acquisition's.
const GLOBAL_PROFILE = "global";

/**
 * The page a quality profile hangs under, by its address.
 *
 * @returns The settings page for the global profile, the acquisition page for a follow's.
 */
function useQualityPage(): string {
  const { name } = useParams({ from: "/quality/$name" });
  return name === GLOBAL_PROFILE ? "cfg" : "acq";
}

/**
 * What says when a follow is searched next, in Acquisition's own words, which the profile's screen repeats.
 *
 * @returns The sentence of a follow, or null while the schedule is unread.
 */
function useNextSearchSaid(): NextSearchSaid {
  const { data: fire } = useGrabNextSearch();
  return (follow) => nextSearchSentence(follow, fire);
}

/**
 * The profile's screen, given Acquisition's words: two features never import each other.
 *
 * @returns The screen.
 */
function QualityPage() {
  return <QualityScreen useNextSearchSaid={useNextSearchSaid} />;
}

// The quality-profile screen: a real route, rendering a final component
// INSIDE the React root — a surface reached directly rather than through the
// legacy fragment. `$title` is percent-encoded and
// NFC-normalised by both ends of the bridge (`go()` below on write,
// `QualityScreen` on read) so a title carrying combining characters survives
// the round trip through the URL unchanged.
//
// TWO SEARCH PARAMS, for a title not followed yet: `title`, what it is called, and `kind`, whether it is a film. The
// path alone names a follow, which says both itself. A title made of digits (« 1917 ») is parsed as a number.
export const qualityRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/quality/$name",
  validateSearch: (raw: Record<string, unknown>): { title?: string; kind?: MediaKind } => ({
    ...(typeof raw.title === "string" || typeof raw.title === "number" ? { title: String(raw.title) } : {}),
    ...mediaSearch(raw),
  }),
  component: gatedScreen(useQualityPage, QualityPage),
});
