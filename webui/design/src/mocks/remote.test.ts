// The remote's mock plays the television: a command comes true on the next read, and every failure a screen draws can
// be asked for.
import { beforeEach, describe, expect, it } from "vitest";
import { mediaRoutes } from "./handlers/media";
import { remoteRoutes } from "./handlers/remote";
import { remoteDials, resetRemoteMock } from "./remote-state";
import { settled } from "./router";

const ask = (operation: string, body?: unknown, deviceId = "1") => {
  const route = remoteRoutes().find((one) => one.operationId === operation)!;
  return settled(200, route.handle({ path: "", parameters: { deviceId }, query: new URLSearchParams(), body })) as {
    status: number; payload: Record<string, any>;
  };
};
const pause = { verb: "pause", expects: { item: "q5", state: "playing" } };

beforeEach(resetRemoteMock);

describe("the mocked televisions", () => {
  it("are four of unlike abilities", () => {
    const listed = ask("readRemoteDevices").payload.devices;
    expect(listed.map((one: any) => one.device.id).sort()).toEqual([1, 2, 5, 6]);
    expect(ask("readRemote", undefined, "5").payload.controls).toContain("volume");
    expect(ask("readRemote", undefined, "2").payload.controls).toEqual(["play", "pause", "stop", "seek"]);
  });

  it("name nobody, and list no phone or browser", () => {
    const said = JSON.stringify(ask("readRemoteDevices").payload);
    // A DEVICE MAY BE NAMED AFTER SOMEBODY (« iPhone de Nadia »): it is not listed, being no television.
    for (const name of ["Camille", "Léa", "Lina", "Théo", "Nadia", "Hugo", "Tom", "profile", "person", "Firefox"]) {
      expect(said).not.toContain(name);
    }
  });

  it("show a command come true, and who asked", () => {
    ask("commandRemote", pause);
    const read = ask("readRemote").payload;
    expect(read.now.state).toBe("paused");
    expect(read.lastAct).toMatchObject({ verb: "pause", mine: true });
  });

  it.each([
    ["refuses", "remote.not_accepted"], ["unanswered", "remote.no_answer"], ["moved", "remote.moved"], ["off", "remote.off"],
  ] as const)("say « %s » with its code", (dial, code) => {
    remoteDials[dial] = true;
    expect(JSON.stringify(ask("commandRemote", pause).payload)).toContain(code);
  });

  it("list nothing while off", () => {
    remoteDials.off = true;
    expect(ask("readRemoteDevices").payload).toEqual({ devices: [], everReady: false });
  });

  it("refuse to replace what plays unless it is named", () => {
    const body = { medium: { provider: "tvdb", providerId: "990101" }, kind: "show", scope: "episode", season: 1, episode: 2 };
    expect(ask("playOnDevice", body).status).toBe(409);
    expect(ask("playOnDevice", { ...body, replaces: "q5" }).status).toBe(200);
    expect(ask("readRemote").payload.played).toMatchObject({ season: 1, episode: 2 });
  });

  it("start one episode and go on with those aired after it", () => {
    const body = { medium: { provider: "tvdb", providerId: "990101" }, kind: "show", scope: "episode", season: 1, episode: 7, replaces: "q5" };
    ask("playOnDevice", body);
    const codes = ask("readRemote").payload.queue.items.map((one: any) => `${one.played.season}.${one.played.episode}`);
    expect(codes.slice(0, 3)).toEqual(["1.7", "1.8", "2.1"]);
    expect(codes).toHaveLength(10);
  });

  it("continue a show where it was left, as the server does", () => {
    const body = { medium: { provider: "tvdb", providerId: "990101" }, kind: "show", scope: "next", replaces: "q5" };
    ask("playOnDevice", body);
    const codes = ask("readRemote").payload.queue.items.map((one: any) => `${one.played.season}.${one.played.episode}`);
    expect(codes.slice(0, 2)).toEqual(["2.5", "2.6"]);
  });

  it("move a playback to another television, and stop the first unless the server will not", () => {
    const moved = ask("continuePlayback", { fromDevice: 1, message: "m" }, "2");
    expect(moved.status).toBe(409);
    const now = ask("readRemote", undefined, "2").payload.now?.item;
    expect(ask("continuePlayback", { fromDevice: 1, message: "m", replaces: now }, "2").payload).toEqual({ outcome: "moved" });
    expect(ask("readRemote", undefined, "2").payload.played).toMatchObject({ season: 2, episode: 5 });
    expect(ask("readRemote").payload.now).toBeUndefined();
  });

  it("say whether each television plays or is paused", () => {
    const listed = () => ask("readRemoteDevices").payload.devices.find((one: any) => one.device.id === 1);
    expect(listed().playingState).toBe("playing");
    ask("commandRemote", pause);
    expect(listed().playingState).toBe("paused");
  });
});

describe("the sheets of what the televisions play", () => {
  const sheet = (operation: string, provider: string, providerId: string, kind: string) =>
    mediaRoutes().find((one) => one.operationId === operation)!
      .handle({ path: "", parameters: { provider, providerId }, query: new URLSearchParams({ kind }), body: undefined }) as Record<string, any>;

  it("name the medium and hold it, a film as a show", () => {
    expect(sheet("readMediaSheet", "tmdb", "990201", "movie")).toMatchObject({
      title: "Minuit à Port-Clair", kind: "movie", year: 2024, owned: true,
    });
    expect(sheet("readMediaSheet", "tvdb", "990101", "show")).toMatchObject({
      title: "Les Veilleurs de brume", owned: true, seasons: [{ number: 1, episodes: 8 }, { number: 2, episodes: 8 }],
    });
  });

  it("hold every episode of the show, season by season", () => {
    const read = sheet("readMediaSeasons", "tvdb", "990101", "show");
    expect(read.owned["1"]).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    expect(read.aired).toEqual({ 1: 8, 2: 8 });
  });
});
