// One address, one file for the three exploration pages: a person, a studio or a network, a saga.
//
// THE FOLLOWS COMPOSE HERE: the pages are the explore feature's, the follows the acquisition feature's, and two
// features never import each other (invariant 7). The route hands the acts in.
//
// THE VIEW IS ON THE ADDRESS — tab, filter, year, what stands open — so that « Retour » from a sheet gives the list
// back as it was left.
import { createRoute } from "@tanstack/react-router";

import { gatedScreen } from "../app/screen-gate";
import { rootRoute } from "../app/root-route";
import { followVerbs } from "../features/acquisition/follow-verbs";
import { useFollows } from "../features/acquisition/queries";
import type { FollowPorts } from "../features/explore/follow-acts";
import { PersonScreen } from "../features/explore/person-screen";
import { SagaScreen } from "../features/explore/saga-screen";
import { StudioScreen } from "../features/explore/studio-screen";
import { exploreView, type ExploreView } from "../features/explore/view";
import { useRights } from "../lib/account";
import { go } from "../lib/navigate";

/** The follows' acts, as the pages ask them. */
function useFollowPorts(): FollowPorts {
  const rights = useRights();
  return {
    follow: (title, offerUndo) =>
      followVerbs.follow(title.title, title.kind, title.ids, undefined, offerUndo, !offerUndo),
    unfollow: (title) => followVerbs.unfollow({ title: title.title, kind: title.kind, ids: title.ids }),
    mayUnfollow: rights.holds("acquisition.follow"),
  };
}

function PersonRouteScreen() {
  const { personId } = personRoute.useParams();
  const view = personRoute.useSearch();
  const follows = useFollows();
  return (
    <PersonScreen key={personId} id={personId} view={view} follows={follows.data} ports={useFollowPorts()}
      onView={(next) => go({ to: "/person/$personId", params: { personId }, search: next, replace: true })} />
  );
}

/** A person's page. */
export const personRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/person/$personId",
  validateSearch: (raw: Record<string, unknown>): ExploreView => exploreView(raw),
  component: gatedScreen(() => "lib", PersonRouteScreen),
});

type StudioSearch = ExploreView & { of?: "network" };

function StudioRouteScreen() {
  const { studioId } = studioRoute.useParams();
  const { of, ...view } = studioRoute.useSearch();
  const follows = useFollows();
  return (
    <StudioScreen key={`${of}:${studioId}`} id={studioId} of={of ?? "studio"} view={view} follows={follows.data} ports={useFollowPorts()}
      onView={(next) => go({
        to: "/studio/$studioId", params: { studioId }, search: of ? { ...next, of } : next, replace: true,
      })} />
  );
}

/** A studio's page; `?of=network` is a network's. */
export const studioRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/studio/$studioId",
  validateSearch: (raw: Record<string, unknown>): StudioSearch =>
    ({ ...exploreView(raw), ...(raw.of === "network" ? { of: "network" as const } : {}) }),
  component: gatedScreen(() => "lib", StudioRouteScreen),
});

type SagaSearch = ExploreView & { name?: string };

function SagaRouteScreen() {
  const { sagaId } = sagaRoute.useParams();
  const { name, ...view } = sagaRoute.useSearch();
  const follows = useFollows();
  return (
    <SagaScreen key={sagaId} id={sagaId} name={name ?? ""} view={view} follows={follows.data} ports={useFollowPorts()}
      onView={(next) => go({
        to: "/saga/$sagaId", params: { sagaId }, search: name ? { ...next, name } : next, replace: true,
      })} />
  );
}

/** A saga's page: it lists what the library lacks, so it is the asking accounts' alone. */
export const sagaRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/saga/$sagaId",
  validateSearch: (raw: Record<string, unknown>): SagaSearch =>
    ({ ...exploreView(raw), ...(typeof raw.name === "string" && raw.name !== "" ? { name: raw.name } : {}) }),
  component: gatedScreen(() => "lib", SagaRouteScreen, ["acquisition.request"]),
});
