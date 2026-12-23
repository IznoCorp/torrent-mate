// The sheet's vertical poster goes through the tiles' poster component (row 641).
//
// WHAT MAKES THIS NON-VACUOUS. The hero painted the poster as a CSS `background-image`, a
// picture that has no error event: a poster that failed left the muted ground and no
// fallback, where the tile of the same medium drew its initials. The poster is now the
// tile's `PosterArtwork`, so a failure draws the same fallback; the wide backdrop, which is
// another picture with another role, stays a background.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { posterArtwork } from "../../lib/engine-drawing";
import { PosterArtwork } from "../../ui/poster";
import { MediaHero, wideVisual } from "./media-hero";
import { heroImage } from "./variants";
import { icons } from "../../lib/shell-doors";

const POSTER = "/api/v1/media/tvdb/333801/poster?kind=show";
const BACKDROP = "/api/v1/media/tvdb/333801/hero";

/** The hero rendered over a title and the pictures the sheet carries. */
function hero(backdrop: string | null, poster: string | null): string {
  return renderToStaticMarkup(
    createElement(MediaHero, {
      title: "Godless", sheet: null, isFilm: false, backdrop, poster, trailer: null, inFlight: false, failed: false,
    }),
  );
}

describe("MediaHero's poster", () => {
  it("draws the tile's own poster component when the sheet has no wide backdrop", () => {
    const tile = renderToStaticMarkup(createElement(PosterArtwork, { artwork: posterArtwork(icons, POSTER, "Godless", "show") }));
    const markup = hero(null, POSTER);
    expect(markup).toContain(tile);
    expect(markup).not.toContain("background-image");
  });

  it("keeps the wide backdrop as the background it is", () => {
    const markup = hero(BACKDROP, POSTER);
    expect(markup).toContain(`url(&#x27;${BACKDROP}&#x27;)`);
    expect(markup).not.toContain("data-poster-owner");
  });

  // The rehearsal's screen reading (finding 15): a backdrop the server lists and cannot serve left a tall
  // empty ground. The probe's verdict takes the backdrop away, and the banner falls back as it does without one.
  it("is no backdrop once its picture failed, and the same backdrop otherwise", () => {
    expect(wideVisual(BACKDROP, BACKDROP)).toBeNull();
    expect(wideVisual(BACKDROP, null)).toBe(BACKDROP);
    // A failure seen on another sheet's picture says nothing of this one.
    expect(wideVisual(BACKDROP, "/api/v1/media/tvdb/1/hero")).toBe(BACKDROP);
    expect(wideVisual(null, null)).toBeNull();
  });

  it("centres the fallback's icon in the banner instead of bleeding it out of a corner", () => {
    const classes = heroImage({ poster: true }).split(" ");
    // The tile's own watermark offsets (`bottom-[-14%] right-[-11%]`) are cancelled and the icon is centred.
    expect(classes).toContain("[&>.pfall_svg]:bottom-auto");
    expect(classes).toContain("[&>.pfall_svg]:right-auto");
    expect(classes).toContain("[&>.pfall_svg]:top-1/2");
    expect(classes).toContain("[&>.pfall_svg]:left-1/2");
    expect(classes).toContain("[&>.pfall_svg]:[translate:-50%_-50%]");
  });
});
