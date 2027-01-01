// A search that concluded nothing with every tracker off says so, and only when the trackers were read.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { useNoTrackerOn } from "./no-tracker";

vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true }) }));

/** What the hook answers over the trackers the cache holds. */
function answered(trackers: { enabled: boolean }[] | undefined, asked = true): string {
  const client = new QueryClient();
  if (trackers !== undefined) client.setQueryData(["/api/v1/trackers"], trackers);
  const Probe = () => createElement("p", null, String(useNoTrackerOn(asked)));
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Probe)));
}

describe("no tracker switched on", () => {
  it("is said when every tracker read is off, or there is none", () => {
    expect(answered([{ enabled: false }, { enabled: false }])).toContain("true");
    expect(answered([])).toContain("true");
  });

  it("is not said when one is on, before the read, or where nothing asks", () => {
    expect(answered([{ enabled: false }, { enabled: true }])).toContain("false");
    expect(answered(undefined)).toContain("false");
    expect(answered([], false)).toContain("false");
  });
});
