// The quality profile is opened at the follow's key the act carries, never at the title two media may share.
//
// WHAT MAKES THIS NON-VACUOUS. The verb opened `/quality/<title>`, and the screen found its follow again by that
// title: with two media of one title the floor reached the first. The door is read for what it was handed.
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  verbs: new Map<string, (value: string, element?: HTMLElement) => void>(),
  opened: [] as string[],
  adding: [] as unknown[],
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element?: HTMLElement) => void) => world.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  screens: { profile: (subject: string, adding?: unknown) => { world.opened.push(subject); world.adding.push(adding); }, releases: vi.fn() },
  bridge: { back: vi.fn() }, panel: undefined, toast: undefined, redraw: vi.fn(),
}));
vi.mock("../../lib/queue", () => ({ queueActions: undefined, queueNow: () => ({ takeable: [] }) }));
vi.mock("./queries", () => ({ releases: undefined }));

await import("./verbs");

/** An element carrying what an act carries beside its verb. */
const carrying = (dataset: Record<string, string>) => ({ dataset }) as unknown as HTMLElement;

beforeEach(() => {
  world.opened.length = 0;
  world.adding.length = 0;
});

describe("« Ouvrir le profil de qualité »", () => {
  it("opens the profile at the follow's key the act carries", () => {
    world.verbs.get("profile")!("Dune", carrying({ followKey: "tmdb:438631" }));
    expect(world.opened).toEqual(["tmdb:438631"]);
  });

  it("says what is being added, for a medium not followed yet", () => {
    world.verbs.get("profile")!("Dune", carrying({ followKey: "tmdb:438631", kind: "movie" }));
    world.verbs.get("profile")!("Dune", carrying({ followKey: "tmdb:438631" }));
    expect(world.opened).toEqual(["tmdb:438631", "tmdb:438631"]);
    expect(world.adding).toEqual([{ title: "Dune", kind: "movie" }, undefined]);
  });

  it("opens the default profile at its own address", () => {
    world.verbs.get("profile")!("global", carrying({}));
    expect(world.opened).toEqual(["global"]);
  });

  it("opens at the title only for an act that carries no key", () => {
    world.verbs.get("profile")!("Dune", carrying({ followKey: "" }));
    expect(world.opened).toEqual(["Dune"]);
  });
});
