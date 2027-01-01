// What the playback mocks serve; the router refuses by right, as the server does.
import { afterEach, describe, expect, it, vi } from "vitest";
import { playbackRoutes } from "./handlers/playback";
import { playbackDials, resetPlaybackDials } from "./playback-state";
import { settled } from "./router";

const who = vi.hoisted(() => ({ account: "camille" }));

vi.mock("./identity.ts", () => ({
  signedInId: () => who.account,
}));

const ask = (operation: string, query = "", parameters: Record<string, string> = {}) => {
  const route = playbackRoutes().find((one) => one.operationId === operation)!;
  return (settled(200, route.handle({ path: "", parameters, query: new URLSearchParams(query), body: undefined })) as {
    payload: Record<string, any>;
  }).payload;
};
const names = (list: { person: { name: string } }[]) => [...new Set(list.map((one) => one.person.name))].sort();

afterEach(() => resetPlaybackDials());

describe("what the playback mocks serve", () => {
  it("is everybody's to who may see, friends included", () => {
    expect(names(ask("readPlaybacks").playbacks)).toEqual(["Hugo", "Lina", "Nadia", "Théo"]);
    expect(names(ask("readViewings", "limit=200").viewings)).toContain("Tom");
    expect(ask("readViewingChoices").people.length).toBeGreaterThan(3);
  });

  it("filters and pages the history", () => {
    const page = ask("readViewings", "person=4&kind=episode&limit=2");
    expect(page.viewings).toHaveLength(2);
    expect(page.total).toBeGreaterThan(2);
    expect(ask("readViewings", "q=port-clair").viewings.every((one: { played: { title: string } }) =>
      one.played.title === "Minuit à Port-Clair")).toBe(true);
  });

  it("lists no device while the remote is off, and once on names nobody", () => {
    expect(ask("readRemoteDevices").devices).toEqual([]);
    playbackDials.remoteOn = true;
    const { devices } = ask("readRemoteDevices");
    expect(devices.some((one: { playing?: unknown }) => one.playing)).toBe(true);
    const said = JSON.stringify(devices);
    // A DEVICE MAY BE NAMED AFTER SOMEBODY (« iPhone de Nadia »): it is not listed, being no television.
    for (const name of ["Camille", "Léa", "Lina", "Théo", "Nadia", "Hugo", "Tom", "profile", "person"]) {
      expect(said).not.toContain(name);
    }
  });
});
