// The sheets of a list, read before anyone opens one: two at a time, each once, no further than the list is looked at. What the
// browser draws from them is `tests/app_e2e/test_sheet_ready.py`'s.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ProviderAddress } from "../lib/held-identity";
import { createQueryClient } from "../lib/query-client";
import { createReadAhead } from "./read-ahead";

// The follows are read for a completeness of theirs: nobody follows anything here.
vi.mock("../features/acquisition/queries", () => ({ followsQuery: () => ({ queryKey: ["follows"] }) }));

const FILMS: ProviderAddress[] = [1, 2, 3, 4].map((id) => ({ provider: "tmdb", id: String(id), kind: "movie" }));

/** The requests out, each with what answers it. */
let out: { address: string; answer: (body: unknown, status?: number) => void }[] = [];
let pictures: string[] = [];

/** Lets what is settled run its course. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  [out, pictures] = [[], []];
  vi.stubGlobal("fetch", (address: string) => new Promise((resolve) => {
    out.push({ address, answer: (body, status = 200) => resolve(new Response(JSON.stringify(body), { status })) });
  }));
  vi.stubGlobal("Image", class {
    set src(address: string) { if (address) pictures.push(address); }
    decode() { return Promise.resolve(); }
  });
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("a list's sheets, read ahead", () => {
  it("asks for two at a time, without their folders, then for each wide picture, and nothing twice", async () => {
    const ahead = createReadAhead(createQueryClient());
    ahead.want(FILMS);
    expect(out.map((one) => one.address)).toEqual(
      ["/api/v1/media/tmdb/1?kind=movie&ahead=true", "/api/v1/media/tmdb/2?kind=movie&ahead=true"]);
    out[0].answer({ title: "One", hero: "/one.jpg" });
    await settled();
    expect(pictures).toEqual(["/one.jpg"]);
    expect(out).toHaveLength(3);
    out[1].answer({ title: "Two", hero: null });
    out[2].answer({ code: "provider.unavailable", title: "", detail: "", status: 503 }, 503);
    await settled();
    out[3].answer({ title: "Four", hero: null });
    await settled();
    ahead.want(FILMS);
    expect(out).toHaveLength(4);
  });

  it("reads a show's seasons too", async () => {
    createReadAhead(createQueryClient()).want([{ provider: "tvdb", id: "9", kind: "show" }]);
    out[0].answer({ title: "Kestrel", hero: null, folderBeingRead: true });
    await settled();
    expect(out[1].address).toBe("/api/v1/media/tvdb/9/seasons?kind=show");
  });

  it("goes no further once the list is left, but for the medium opened", async () => {
    const ahead = createReadAhead(createQueryClient());
    ahead.want(FILMS);
    ahead.leave(FILMS[1]);
    out[0].answer({ title: "One", hero: "/left.jpg" });
    out[1].answer({ title: "Two", hero: "/opened.jpg" });
    await settled();
    expect(pictures).toEqual(["/opened.jpg"]);
    expect(out).toHaveLength(2);
  });
});
