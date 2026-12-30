// The quality screen's address finds a follow, or the one-off request its medium's key names.
//
// WHAT MAKES THIS NON-VACUOUS. The follows' read lists no request: the screen of a season asked once found nothing and
// said « Ce média n'est pas suivi ».
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { useFollowAt } from "./own-quality";

vi.mock("./store-access", () => ({ useUiState: () => ({ scen: "" }) }));

const FOLLOWS = "/api/v1/acquisition/followed";
const REQUEST = { title: "Nebula", kind: "show", ids: { tvdb: 4242 }, addedAt: 1 };

/** What the hook answers over a cache holding no follow and one request. */
function readAt(subject: string, kind?: "movie" | "show"): string {
  const client = new QueryClient();
  client.setQueryData([FOLLOWS, ""], []);
  client.setQueryData([FOLLOWS, "request", "tvdb:4242", ""], [REQUEST]);
  const Probe = () => {
    const found = useFollowAt(subject, kind);
    return createElement("p", null, `${found.follow?.title ?? "none"} ${found.request === true}`);
  };
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Probe)));
}

describe("the follow a quality screen's address names", () => {
  it("is the one-off request of the key when no follow carries it, never for a film or a title", () => {
    expect(readAt("tvdb:4242")).toBe("<p>Nebula true</p>");
    expect(readAt("tvdb:4242", "movie")).toBe("<p>none false</p>");
    expect(readAt("Nebula")).toBe("<p>none false</p>");
  });
});
