// The acts' page says « no act waits » only once the queue was read.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { queuedActsQuery } from "../../lib/queued-acts";
import { NothingQueued } from "./system-index";

/** What the component draws over a cache. */
function drawn(client: QueryClient): string {
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(NothingQueued)));
}

describe("the acts' page", () => {
  it("says nothing is waiting only once the queue was read", async () => {
    await i18next.changeLanguage("fr");
    const client = new QueryClient();
    const sentence = i18next.t("screens.system.noActs");
    expect(drawn(client)).not.toContain(sentence);
    client.setQueryData(queuedActsQuery.queryKey, { acts: [] });
    expect(drawn(client)).toContain(sentence);
  });
});
