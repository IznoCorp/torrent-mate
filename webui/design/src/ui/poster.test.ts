// A poster's address is data, and the markup spelling draws it inert (N9 of the K2-11 correction round).
//
// WHAT MAKES THIS NON-VACUOUS. The label beside it was escaped and the address
// was not: an address carrying a double quote closed `src` and wrote the rest as
// attributes of the picture — an `onerror` handler among them — now that v1
// serves the address from a provider and from the library's folders.
import { describe, expect, it } from "vitest";
import { posterArtworkMarkup, replaceFailedPoster } from "./poster";

describe("a poster's markup", () => {
  it("draws an address carrying a double quote inert", () => {
    const markup = posterArtworkMarkup({ source: 'poster.webp" onerror="alert(1)', icon: "", label: "Silo" });
    expect(markup).toBe('<img src="poster.webp&quot; onerror=&quot;alert(1)" alt="" loading="lazy">');
    expect(markup).not.toContain('" onerror="');
  });
});

// A picture the browser could not draw (a dead address, or a host the page's policy blocks) is
// replaced by the fallback it would have been given with no address: no broken-image mark.
//
// WHAT MAKES THIS NON-VACUOUS. The suite has no DOM, so the image is a hand-made fake with the
// three members the handler reads; before the fix there is no handler and the import is missing.
describe("a poster that failed to load", () => {
  const artwork = { source: "https://www.thetvdb.com/banners/posters/1-1.jpg", icon: "<path/>", label: "Oggy" };

  /** A fake `<img>` as the browser reports it to an `error` listener. */
  function failedImage(src: string) {
    return { tagName: "IMG", outerHTML: `<img src="${src}">`, getAttribute: (name: string) => (name === "src" ? src : null) };
  }

  it("is replaced by the fallback the same artwork draws without an address", () => {
    posterArtworkMarkup(artwork);
    const image = failedImage(artwork.source);
    replaceFailedPoster(image);
    expect(image.outerHTML).toBe(posterArtworkMarkup({ ...artwork, source: undefined }));
  });

  it("leaves a picture that is not a poster alone", () => {
    const image = failedImage("https://www.gravatar.com/avatar/x");
    replaceFailedPoster(image);
    expect(image.outerHTML).toBe('<img src="https://www.gravatar.com/avatar/x">');
  });
});
