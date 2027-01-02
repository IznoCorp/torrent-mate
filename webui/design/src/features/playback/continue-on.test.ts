// « Continuer sur… »: one request, the new player's remote once it has taken over, and the reason said where it has not.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import { installSharedQueryClient } from "../../lib/query-client";
import { continueOn, forgetContinue, type Source } from "./continue-on";
import { remoteState, resetRemoteSession } from "./remote-session";

const gone = vi.hoisted(() => ({ to: [] as unknown[] }));
vi.mock("../../lib/navigate", () => ({ go: (where: unknown) => { gone.to.push(where); } }));
const page = vi.hoisted(() => ({ shown: [] as { message: string; standing?: boolean }[], hidden: 0 }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: (said: { message: string }) => { page.shown.push(said); }, hide: () => { page.hidden += 1; } },
  panel: undefined, screens: undefined,
}));

const TARGET = { id: 2, name: "Télé de la chambre", kind: "television" as const };
const SOURCE: Source = { deviceId: 1, name: "Télé du salon", title: "Heat", expects: "q1" };

let sent: { url: string; body: Record<string, unknown> }[] = [];
let answer: () => Response;
const answered = (outcome: string) => () => new Response(JSON.stringify({ outcome }), { status: 200 });
const refusal = (status: number, code: string) => () =>
  new Response(JSON.stringify({ status, title: "refused", detail: "x", code }), { status });

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  vi.useFakeTimers();
  sent = [];
  gone.to = [];
  page.shown = [];
  page.hidden = 0;
  vi.stubGlobal("location", { pathname: "/playback/1" });
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    sent.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : {} });
    return answer();
  });
  installSharedQueryClient(new QueryClient());
  resetRemoteSession();
  forgetContinue();
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("continue on another player", () => {
  it("asks once, and hands the remote to the new player once it has taken over", async () => {
    answer = answered("moved");
    const first = continueOn(TARGET, SOURCE, null);
    const second = continueOn(TARGET, SOURCE, null);
    await Promise.all([first, second]);
    expect(sent).toHaveLength(1);
    expect(sent[0].url).toMatch(/\/remote\/devices\/2\/continue$/);
    expect(sent[0].body).toEqual({ fromDevice: 1, expects: "q1", message: "La lecture continue sur Télé de la chambre." });
    expect(remoteState().deviceId).toBe(2);
    expect(gone.to).toEqual([{ to: "/playback/$deviceId", params: { deviceId: "2" }, replace: true }]);
    expect(remoteState().message?.text).toBe("La lecture continue sur Télé de la chambre.");
  });

  it("takes the page's « starting » off once the playback has moved", async () => {
    answer = answered("moved");
    await continueOn(TARGET, { ...SOURCE, expects: undefined, playId: "play-1" }, null);
    expect(page.shown).toEqual([{ message: "Lancement sur Télé de la chambre…", standing: true }]);
    expect(page.hidden).toBe(1);
  });

  it("says that both play when the first one could not be stopped", async () => {
    answer = answered("both");
    await continueOn(TARGET, SOURCE, null);
    expect(remoteState().message?.text).toBe(
      "Télé de la chambre a démarré, mais la lecture sur Télé du salon n'a pas pu être arrêtée\u00a0: elle tourne sur les deux.",
    );
    expect(remoteState().deviceId).toBe(2);
  });

  it.each([
    ["remote.not_started", "Télé de la chambre n'a pas démarré. La lecture continue sur Télé du salon."],
    ["remote.not_accepted", "Télé de la chambre a refusé. La lecture continue sur Télé du salon."],
    ["remote.no_answer", "Télé de la chambre n'a pas répondu. La lecture continue sur Télé du salon."],
    ["remote.device_gone", "Télé de la chambre n'est plus joignable. La lecture continue sur Télé du salon."],
    ["remote.moved", "La lecture vient de changer\u00a0: rien n'a été lancé."],
  ])("stays where it was and says why: %s", async (code, said) => {
    answer = refusal(409, code);
    await continueOn(TARGET, SOURCE, null);
    expect(remoteState().message?.text).toBe(said);
    expect(gone.to).toEqual([]);
  });
});
