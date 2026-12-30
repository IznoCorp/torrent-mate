// The sheet's vertical poster goes through the tiles' poster component (row 641).
//
// WHAT MAKES THIS NON-VACUOUS. The hero painted the poster as a CSS `background-image`, a
// picture that has no error event: a poster that failed left the muted ground and no
// fallback, where the tile of the same medium drew its initials. The poster is now the
// tile's `PosterArtwork`, so a failure draws the same fallback; the wide backdrop is laid over it once it is here.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { posterArtwork } from "../../lib/engine-drawing";
import { PosterArtwork } from "../../ui/poster";
import { MediaHero } from "./media-hero";
import { heroImage } from "./variants";
import { icons } from "../../lib/shell-doors";
import { wideArrival } from "../../lib/wide-picture";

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
  afterEach(() => { vi.unstubAllGlobals(); });

  it("draws the tile's own poster component when the sheet has no wide backdrop", () => {
    const tile = renderToStaticMarkup(createElement(PosterArtwork, { artwork: posterArtwork(icons, POSTER, "Godless", "show") }));
    const markup = hero(null, POSTER);
    expect(markup).toContain(tile);
    expect(markup).not.toContain("background-image");
  });

  it("keeps the poster for as long as the wide picture is not here, in a band of its final size", () => {
    const markup = hero(BACKDROP, POSTER);
    expect(markup).toContain(`src="${POSTER}"`);
    expect(markup).not.toContain("hero/wide");
    expect(markup).not.toContain("data-no-poster");
  });

  it("draws the wide picture alone, from the first frame, once it was read ahead", async () => {
    vi.stubGlobal("Image", class { src = ""; decode = () => Promise.resolve(); });
    await wideArrival(BACKDROP, true);
    const markup = hero(BACKDROP, POSTER);
    expect(markup).toContain("hero/wide");
    expect(markup).not.toContain(POSTER);
    expect(markup).not.toContain("animate-artwork-fade");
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
