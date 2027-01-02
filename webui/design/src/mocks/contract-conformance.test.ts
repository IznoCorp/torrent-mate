// What the layer ANSWERS, held against what the contract declares.
//
// THE HOLE THIS FILLS, and `check-mock-seeds.py` names it in its own words:
// « handlers, so a handler ignoring its seed passes here ». That guard reads
// SEEDS. A payload a handler composes — a listing's `matching` and `loaded`, a
// card built by `grabForFollow`, a sheet assembled from five families — touches no
// seed, so the two required fields this lot added to the listing were checked by
// nothing but the surface that happened to read them.
//
// Measured consequence, before this file existed: dropping `matching` from the
// listing handler makes `getNextPageParam` compare `held < undefined`, which is
// `false`, so the list ends after one page under an end mark that says the
// library is exhausted — and every guard stays green.
//
// WHAT IT HOLDS, and it is deliberately narrow: every REQUIRED property of a
// declared response is present in the answer. Not types, not formats, not
// extra properties — a full validator here would be a second implementation of
// the contract, and the value is in the one question no reader was asking.
import { describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import { routes } from "./handlers";
import { journeyIdOf } from "./held-card";
import { mockState, resetMockState } from "./state";
import type { components } from "../contract/types";
import type { MockRequest } from "./router";

type Shape = {
  required?: string[];
  properties?: Record<string, unknown>;
  $ref?: string;
  type?: string;
  items?: Shape;
};

const CONTRACT = contract as unknown as {
  paths: Record<string, Record<string, {
    operationId?: string;
    parameters?: { name: string; in: string; required?: boolean }[];
    responses: Record<string, { content?: Record<string, { schema?: Shape }> }>;
  }>>;
  components: { schemas: Record<string, Shape> };
};

/** Follows a `$ref` to the shape it names. */
function resolved(shape: Shape | undefined): Shape | undefined {
  if (shape?.$ref === undefined) return shape;
  const name = shape.$ref.split("/").pop() as string;
  return CONTRACT.components.schemas[name];
}

/** The success response's shape for one operation, or undefined. */
function successShape(operation: {
  responses: Record<string, { content?: Record<string, { schema?: Shape }> }>;
}): Shape | undefined {
  const answer = operation.responses["200"] ?? operation.responses["201"];
  return resolved(answer?.content?.["application/json"]?.schema);
}

/** The one file the catalogue does not know, which the answer is given of: the seed holds none. */
const OFF_CATALOGUE: components["schemas"]["OffCatalogueShow"] = {
  ref: { provider: "tvdb", providerId: "501" }, title: "Demo", year: 2020, catalogueReadAt: 1, seasons: [{ season: 1, episodes: 10, last: 10 }],
  files: [{
    id: 1, name: "S01E12 - Demo.mkv", folder: "tv/Demo/Saison 01", disk: "Disk1", sizeBytes: 1, season: 1, episode: 12,
    lastEpisode: 12, nearby: [],
  }],
};

/** A value for each path parameter, taken from what the layer really holds. */
const KNOWN_VALUE: Record<string, string> = {
  mediaId: "Backrooms 2026",
  title: "Silo",
  // A follow the layer holds, by its medium's key (K3-G1): Silo's TVDB id, a show's first.
  followedId: "tvdb:403245",
  folder: "Backrooms.2026.MULTi.2160p.WEB-DL",
  // A medium the layer holds — Silo — so a read about one answers a whole
  // record rather than the empty answer of an identity nobody carries.
  provider: "tmdb",
  providerId: "125988",
  // The same medium, as `previewLibraryDeletion` names it.
  media: "tmdb:125988",
  infoHash: "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb",
  tracker: "v3x.club",
  // A journey the layer holds, by the key its card serves (K4b-G1).
  journeyId: journeyIdOf("Lucky"),
  actionId: "library-status",
  check: "poster_present",
  settingId: "paths.torrent_complete_dir",
  key: "paths.torrent_complete_dir",
  // A configuration file the layer holds the content of: the read answers it,
  // and the write names it.
  name: "ranking.json5",
  id: "1",
  // A person and a studio the exploration seeds hold.
  personId: "900001",
  studioId: "9001",
  runUid: "2b598104071b470fb27ea0dd2c357a0f",
};

describe("every answer carries what the contract requires of it", () => {
  const table = routes();

  it("has a corpus, and it is the whole table", () => {
    // A FLOOR, because « every route conformed » and « no route was read » are
    // the same green line otherwise.
    expect(table.length).toBeGreaterThanOrEqual(40);
  });

  for (const route of table) {
    if (route.method !== "GET") continue;
    const declared = CONTRACT.paths[route.template]?.[route.method.toLowerCase()];
    it(`${route.operationId} answers every required field`, () => {
      expect(declared).toBeDefined();
      const shape = successShape(declared!);
      if (shape === undefined) return;

      resetMockState();
      mockState().offCatalogue.shows = [OFF_CATALOGUE];
      mockState().offCatalogue.unplaced = [{
        ref: null, title: "Demo", year: 2020, files: [{ id: 2, name: "Demo.mkv", folder: "tv/Demo/raw", disk: "Disk1", sizeBytes: 1 }],
      }];
      const parameters: Record<string, string> = {};
      for (const segment of route.template.split("/")) {
        if (segment.startsWith("{")) {
          const name = segment.slice(1, -1);
          parameters[name] = KNOWN_VALUE[name] ?? "1";
        }
      }
      const query = new URLSearchParams();
      for (const parameter of declared!.parameters ?? []) {
        if (parameter.in === "query" && parameter.required === true) {
          query.set(parameter.name, KNOWN_VALUE[parameter.name] ?? "1");
        }
      }
      // NAMED BY ONE OF THREE SELECTORS, none of which is required alone.
      if (route.operationId === "readFolderIdentity") query.set("folder", "/disk1/movies/Demo (2020)");
      const request: MockRequest = {
        path: route.template, parameters, query, body: undefined,
      };
      const answered = route.handle(request);

      const wanted = shape.type === "array"
        ? resolved(shape.items)
        : shape;
      const required = wanted?.required ?? [];
      if (required.length === 0) return;

      // An ARRAY answer is held on its FIRST element: the contract describes
      // what an element is, and an empty list is a legitimate answer that says
      // nothing about the shape.
      const subject = Array.isArray(answered) ? answered[0] : answered;
      if (subject === undefined || subject === null) return;
      const missing = required.filter(
        (field) => !(field in (subject as Record<string, unknown>)));
      expect(missing, `${route.operationId} is missing ${missing.join(", ")}`)
        .toEqual([]);

      // AND ONE LEVEL DOWN (B-471): a property declared as a list of a schema
      // is held on its first element too. `readMediaSeasons` declared
      // `Season[]` and answered the sheet's catalogue, a different shape at
      // one operation, and a reading of the first level alone could not see it.
      const lackingInElement: string[] = [];
      for (const [name, property] of Object.entries(wanted?.properties ?? {})) {
        const list = property as Shape;
        if (list.type !== "array") continue;
        const element = resolved(list.items);
        const first = ((subject as Record<string, unknown>)[name] as unknown[] | undefined)?.[0];
        if (!element?.required || first === undefined || first === null) continue;
        for (const field of element.required) {
          if (!(field in (first as Record<string, unknown>))) lackingInElement.push(`${name}[0].${field}`);
        }
      }
      expect(lackingInElement, `${route.operationId} answers elements missing ${lackingInElement.join(", ")}`)
        .toEqual([]);
    });
  }
});
