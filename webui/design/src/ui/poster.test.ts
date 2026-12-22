// A poster's address is data, and the markup spelling draws it inert (N9 of the K2-11 correction round).
//
// WHAT MAKES THIS NON-VACUOUS. The label beside it was escaped and the address
// was not: an address carrying a double quote closed `src` and wrote the rest as
// attributes of the picture — an `onerror` handler among them — now that v1
// serves the address from a provider and from the library's folders.
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import { PosterArtwork, posterArtworkMarkup, replaceFailedPoster } from "./poster";

// The suite has no DOM, so a component's state is held by hand: `useState` keeps its value here
// and a render is a plain call of the component.
const held = vi.hoisted(() => ({ value: undefined as unknown }));
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => [held.value ?? initial, (next: unknown) => void (held.value = next)],
}));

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

// A picture React draws is React's: the document's listener swapping it behind React's back
// detaches the node React then tries to remove (`NotFoundError`). The component says it is React's
// (`data-poster-owner`) and the listener leaves it, whatever source it carries. The string spelling
// cannot carry the mark: its markup is pinned byte for byte.
describe("a poster React draws", () => {
  const artwork = { source: "/api/v1/media/tvdb/1/poster?kind=show", icon: "<path/>", label: "Oggy" };

  /** The `<img>` the component returns, as a fake the document's listener can be handed. */
  function imageOf(element: ReactElement<Record<string, unknown>>) {
    const props = element.props;
    let touched = false;
    return {
      tagName: "IMG",
      get outerHTML() {
        return "<img>";
      },
      set outerHTML(_: string) {
        touched = true;
      },
      getAttribute: (name: string) => (name === "src" ? (props.src as string) : ((props[name] as string) ?? null)),
      wasTouched: () => touched,
    };
  }

  it("is left alone by the document's listener and draws its own fallback", () => {
    held.value = undefined;
    posterArtworkMarkup(artwork); // the same source, registered by a string surface
    const picture = PosterArtwork({ artwork }) as ReactElement<Record<string, unknown>>;
    const image = imageOf(picture);

    replaceFailedPoster(image);
    expect(image.wasTouched()).toBe(false);

    (picture.props.onError as () => void)();
    const drawn = PosterArtwork({ artwork }) as ReactElement<Record<string, unknown>>;
    expect(drawn.props["data-part"]).toBe("card/poster-fallback");
  });
});
