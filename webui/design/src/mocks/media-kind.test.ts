// Row 533 (D14): the mock answers the media address as the server does — a `?kind=` that names
// the other kind than the medium's is the only kind asked, and it finds nothing.
import { describe, expect, it } from "vitest";
import MEDIA_SHEETS from "./seeds/media-sheets.json";
import { routes } from "./handlers";
import { resolve } from "./router";

type Sheet = { title: string; kind: string; ids: Record<string, string | number> };

/**
 * Asks the mock for one sheet.
 *
 * @param provider The provider the address names.
 * @param id The identifier at that provider.
 * @param kind The `?kind=` the address carries, or none.
 * @returns What the mock answered.
 */
function ask(provider: string, id: string, kind?: string): unknown {
  const path = `/media/${provider}/${id}`;
  const found = resolve(routes(), "GET", path);
  if (found === null) throw new Error("no readMediaSheet route");
  return found.route.handle({
    path,
    parameters: found.parameters,
    query: new URLSearchParams(kind ? { kind } : {}),
    body: undefined,
  });
}

const SEED = Object.values(MEDIA_SHEETS as unknown as Record<string, Sheet>).find((sheet) => sheet.ids?.tmdb !== undefined);

describe("the mock's media sheet", () => {
  it("answers the medium under the kind it is, and under none", () => {
    expect(SEED).toBeDefined();
    const seed = SEED as Sheet;
    const other = seed.kind === "movie" ? "show" : "movie";
    expect((ask("tmdb", String(seed.ids.tmdb), seed.kind) as Sheet | null)?.title).toBe(seed.title);
    expect((ask("tmdb", String(seed.ids.tmdb)) as Sheet | null)?.title).toBe(seed.title);
    // The other kind is the only one tried, and no sheet of that kind carries this number.
    expect((ask("tmdb", String(seed.ids.tmdb), other) as Sheet | null)?.title).not.toBe(seed.title);
  });
});
