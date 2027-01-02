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
import { offeredPauses } from "../features/acquisition/follow-pause";
import { followActions, useFollows } from "../features/acquisition/queries";
import { MediaScreen } from "../features/media/media-screen";
import { EpisodeOpening, PlayOnTelevision } from "../features/playback/remote-start-button";
import { SeenBy } from "../features/playback/seen-by";
import { MediaCrossSeed } from "../features/trackers/media-cross-seed";
import { useRights } from "../lib/account";
import { mediaSearch, type MediaKind } from "../lib/held-identity";
import { unreadOf } from "../lib/unread";
import { gatedScreen } from "../app/screen-gate";

// THE FOLLOWS AND THE CROSS-SEED COMPOSE HERE. The media screen says whether its
// medium is followed and pauses its follow, and the follows are the acquisition feature's; it shows
// the medium's cross-seed, and that block is the trackers feature's: two
// features never import each other (invariant 7), so the route hands one to
// the other.
function MediaRouteScreen() {
  const { kind } = mediaRoute.useSearch();
  const rights = useRights();
  // THE SHEET WATCHES THE FOLLOWS: they are read through a door that tells React nothing, so a follow removed in another
  // tab stayed drawn, with its pause, until something else moved the page.
  const follows = useFollows();
  return (
    <MediaScreen
      kind={kind}
      readFollows={() => followActions?.all() ?? []}
      followsUnread={unreadOf(follows)}
      followPauses={(follow) => offeredPauses(follow, rights)}
      crossSeed={(provider, id, kind) => <MediaCrossSeed provider={provider} identifier={id} kind={kind} />}
      seenBy={(provider, id, kind, aired) => <SeenBy provider={provider} id={id} kind={kind} total={aired} />}
      playOn={(medium) => <PlayOnTelevision {...medium} />}
      openEpisode={(medium, season, episode) => <EpisodeOpening {...medium} season={season} episode={episode} />}
    />
  );
}

// The media sheet: ONE screen for every medium, reached from a poster, a tile,
// a suggestion or a panel act.
//
// THE ADDRESS IS THE ONE THE CONSTITUTION WRITES. DOIT-11 says the sheet « est
// atteignable par un lien stable (`/media/:provider/:id`) », and production
// already serves exactly that. It used to be `/mediasheet/$title` here — while
// the screen DISPLAYED `/media/tvdb/<id>` in its own bar, showing a stable link
// it did not honour. A title is what the catalogue is keyed by, not what a
// medium IS: two works can share one, and a rename breaks every link to it.
//
// A medium with no provider id has no address here, and that is §11's single
// explicit exception rather than a gap: the surface must lead to the
// resolution, never to a dead link.
//
// ONE search param, `kind` (row 533, D14): TMDB numbers a film and a TV show
// apart, so `/media/tmdb/53565` names both and the server could only guess —
// it guessed the show. `?kind=movie|show` says which; the PATH stays DOIT-11's
// stable identity, and an address that carries no kind reads as it always did
// (the show first). Anything but the two tokens is no kind. There is no
// open-season state to carry: a season's `Disclosure` opens per render and is
// toggled natively by the finger.
type MediaSearchParams = { kind?: MediaKind };
export const mediaRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/media/$provider/$id",
  validateSearch: (raw: Record<string, unknown>): MediaSearchParams => mediaSearch(raw),
  // A SHEET READS THE LIBRARY: opened by its address without that right, it answers as an address nobody serves.
  component: gatedScreen(() => "lib", MediaRouteScreen),
});
