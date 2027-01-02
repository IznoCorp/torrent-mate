// The « Par défaut : … » sentence of each right names the roles the baseline seeds with it.
//
// WHAT MAKES THIS NON-VACUOUS. The sentences were written by hand and contradicted the seeded roles: the Plex
// guest was named a default holder of the request, the follow and the pilot rights it is not seeded with, the
// requester was named nowhere, and the household member held a quality right the baseline does not give it
// (journeys of 2026-12-25). The holders are read from the migration that seeds them.
import { describe, expect, it } from "vitest";
import FR from "./fr.json";
import EN from "./en.json";

import { RIGHTS } from "../lib/rights";
import BASELINE from "../../../../personalscraper/app/store/migrations/028_baseline.sql?raw";
import COMMAND from "../../../../personalscraper/app/store/migrations/057_playback_command_right.sql?raw";

// The ordinary roles, in the order the sentences name them. The admin holds every right and is named first.
const ORDINARY = ["household", "plex-guest", "requester", "local-guest"] as const;

/** The ordinary roles the migrations seed with one right. */
function seededWith(right: string): string[] {
  const held = [...BASELINE.matchAll(/INSERT INTO role_right \(role_id, right_name\) VALUES \('([^']+)', '([^']+)'\);/g)]
    .filter((match) => match[2] === right).map((match) => match[1]);
  const added = [...COMMAND.matchAll(/SELECT id, '([^']+)' FROM role WHERE id = '([^']+)'/g)]
    .filter((match) => match[1] === right).map((match) => match[2]);
  return ORDINARY.filter((role) => held.includes(role) || added.includes(role));
}

/** Every right a holders table words, with its sentence. */
function sentences(node: unknown, path: string[] = []): [string, string][] {
  if (typeof node === "string") return [[path.join("."), node]];
  return Object.entries(node as Record<string, unknown>).flatMap(([key, value]) => sentences(value, [...path, key]));
}

describe.each([["fr", FR], ["en", EN]] as const)("the default holders of each right, in %s", (_language, catalogue) => {
  const names = catalogue.roles.seed as Record<string, string>;

  it.each(sentences(catalogue.access.holders))("%s names the roles seeded with it", (right, sentence) => {
    const seeded = seededWith(right);
    for (const role of ORDINARY) {
      // « every role » names none of them, and holds for a right every ordinary role is seeded with.
      const named = sentence.includes(names[role]);
      if (seeded.length === ORDINARY.length) expect(named, `${right}: ${role}`).toBe(false);
      else expect(named, `${right}: ${role}`).toBe(seeded.includes(role));
    }
  });

  // A RIGHT WITH NO SENTENCE printed its key under its name on « Nouveau rôle » (read as each account, 2027-01-02).
  it("words every right there is", () => {
    expect(sentences(catalogue.access.holders).map(([right]) => right).sort()).toEqual([...RIGHTS].sort());
  });

  it("reads the migrations' seeds", () => {
    expect(seededWith("playback.command")).toEqual(["household"]);
    expect(seededWith("library.read")).toEqual([...ORDINARY]);
    expect(seededWith("acquisition.request")).toEqual(["household", "requester"]);
  });
});
