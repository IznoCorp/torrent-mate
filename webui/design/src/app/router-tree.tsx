// The route tree, and the failure a thrown screen renders instead of nothing.
//
// It is the shell's, and it is not the shell: the boot decides WHEN things
// happen, this file decides WHICH addresses exist. `router` is a module
// constant because the `Register` declaration below is typed off it — a
// function returning one could not be named in a type.
import { createRouter } from "@tanstack/react-router";
import { parseTextSearch, writeTextSearch } from "./text-search";
import { useTranslation } from "react-i18next";
import { history } from "./history-bridge";
import { rootRoute } from "./root-route";
import { accountRoute } from "../routes/account";
import { acquisitionRoute } from "../routes/acquisition";
import { addRoute } from "../routes/add";
import { rootAddressRoute } from "../routes/index";
import { libraryRoute } from "../routes/library";
import { maintenanceRoute } from "../routes/maintenance";
import { settingsRoute } from "../routes/settings";
import { systemRoute } from "../routes/system";
import { noAccessRoute } from "../routes/no-access";
import { accountsRoute } from "../routes/accounts";
import { discoverRoute } from "../routes/discover";
import { trackersRoute } from "../routes/trackers";
import { mediaRoute } from "../routes/media-sheet";
import { personRoute, sagaRoute, studioRoute } from "../routes/explore";
import { runRoute } from "../routes/run";
import { qualityRoute } from "../routes/quality";
import { rankingRoute } from "../routes/ranking";
import { roleCreateRoute } from "../routes/role-create";
import { accountCreateRoute } from "../routes/account-create";
import { rulesRoute } from "../routes/rules";
import { ruleCreateRoute } from "../routes/rule-create";
import { ruleRoute } from "../routes/rule";
import { releasesRoute } from "../routes/releases";
import { playbackRoute, playbackDeviceRoute } from "../routes/playback";
import { resolutionRoute } from "../routes/resolution";
import { devLotsRoute } from "../routes/dev-lots";
import { DEV_PAGES_BUILT_IN } from "../lib/dev-pages";

declare global {
  interface Window {
    __routeur: typeof router;
  }
}

// A thrown component used to fail into a bare `null` — the exact failure
// shape this whole architecture exists to kill: a blank frame with
// nothing on screen saying why, and nothing in the console pointing at it
// either, since React only reports past an error boundary. This one is a
// VISIBLE failure instead, styled with the document's own tokens rather
// than an inline guess, so it reads as part of the interface it failed
// inside rather than as an unstyled crash page.
function ScreenError({ error }: { error: unknown }) {
  console.error(error);
  const { t } = useTranslation();
  return (
    <div
      style={{
        position: "absolute",
        inset: 0,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: "24px",
        textAlign: "center",
        background: "var(--color-background)",
        color: "var(--color-danger)",
      }}
    >
      {t("screens.error.message")}
    </div>
  );
}

export const router = createRouter({
  routeTree: rootRoute.addChildren([
    // The pages, one address each. Their components render nothing: a page's
    // markup lands in the legacy `#view` through the page host, and declaring
    // the route is what makes the address KNOWN rather than nobody's.
    rootAddressRoute,
    acquisitionRoute,
    libraryRoute,
    trackersRoute,
    discoverRoute,
    systemRoute,
    maintenanceRoute,
    settingsRoute,
    accountRoute,
    noAccessRoute,
    playbackRoute,
    accountsRoute,
    // The screens, which do render.
    qualityRoute,
    rankingRoute,
    roleCreateRoute,
    accountCreateRoute,
    runRoute,
    addRoute,
    mediaRoute,
    personRoute,
    studioRoute,
    sagaRoute,
    rulesRoute,
    ruleCreateRoute,
    ruleRoute,
    releasesRoute,
    resolutionRoute,
    playbackDeviceRoute,
    // The development pages, in the builds that carry them (see the route).
    ...(DEV_PAGES_BUILT_IN ? [devLotsRoute] : []),
  ]),
  history,
  parseSearch: parseTextSearch,
  stringifySearch: writeTextSearch,
  // The document is also read under other paths than `/`. The router's built-in not-found fallback
  // would print « Not Found » into the mount node; the fallback DOCUMENT
  // already serves any unknown path (see serve.py), so a second one here
  // would only duplicate it — silenced rather than left to a default. A
  // thrown error is a different failure and gets a different answer: see
  // `ScreenError` above.
  defaultNotFoundComponent: () => null,
  defaultErrorComponent: ScreenError,
});
// Registers `router` as THE router for every `useParams`/`useNavigate` call
// in the tree, so a screen component (in its own file, importing neither
// `router` nor `rootRoute` — that would cycle back to this module) still gets
// fully typed params from a bare path literal like `/quality/$name`.
declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
