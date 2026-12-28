// The completeness of a followed FILM is never asked: a film has no season, and the address answers 404.
//
// WHAT MAKES THIS NON-VACUOUS. The hook is mounted over a real query client, whose observer builds the read; the same
// follow as a series asks for it, so the film's silence is the kind's and not a read that never leaves.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { useFollowCompleteness } from "./queries";

/**
 * Whether the sheet of a followed medium asks for its completeness.
 *
 * @param kind The medium's kind.
 * @returns True when the read is wanted.
 */
function asks(kind: "movie" | "show"): boolean {
  let status = "";
  const Sheet = () => {
    status = useFollowCompleteness({ title: "Ronin", kind, ids: { tmdb: 8195 } } as never).fetchStatus;
    return null;
  };
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Sheet)));
  return status === "fetching";
}

describe("a followed medium's completeness", () => {
  it("is asked for a series and never for a film", () => {
    expect([asks("show"), asks("movie")]).toEqual([true, false]);
  });
});
