// A screen left in the background reads everything again when it comes back ([554]).
//
// WHAT MAKES THIS NON-VACUOUS. Every read is kept for ever (`staleTime: Infinity`) and refreshed by
// the stream's events alone; a read no event names — the settings, a tracker's figures — stayed as it
// was first read until the page was loaded again, and a phone's installed app is never loaded again:
// it is put away and taken back. The return is the reload nobody does.
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { AWAY_MS, installForegroundRefresh } from "./foreground-refresh";

/**
 * A page whose visibility a test moves.
 *
 * @returns The page, and the hand that hides and shows it.
 */
function page() {
  const listeners = new Set<() => void>();
  const target = {
    visibilityState: "visible" as "visible" | "hidden",
    addEventListener: (_: string, listener: () => void) => void listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => void listeners.delete(listener),
  };
  const turn = (state: "visible" | "hidden") => {
    target.visibilityState = state;
    for (const listener of [...listeners]) listener();
  };
  return { target, turn, listeners };
}

describe("the return to the foreground", () => {
  it("reads every read again after an absence, and nothing after a glance away", () => {
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
    const { target, turn } = page();
    let now = 1_000;
    installForegroundRefresh(client, target, () => now);

    turn("hidden");
    now += AWAY_MS - 1;
    turn("visible");
    expect(invalidate).not.toHaveBeenCalled();

    turn("hidden");
    now += AWAY_MS;
    turn("visible");
    expect(invalidate).toHaveBeenCalledTimes(1);

    // SHOWN TWICE WITH NO ABSENCE BETWEEN reads nothing more.
    turn("visible");
    expect(invalidate).toHaveBeenCalledTimes(1);
  });

  it("leaves a deletion's list as its confirmation shows it, and reads the others again", () => {
    const client = new QueryClient();
    const preview = ["/api/v1/library/deletion-preview", "movie"];
    const follows = ["/api/v1/acquisition"];
    client.setQueryData(preview, {});
    client.setQueryData(follows, []);
    const { target, turn } = page();
    let now = 0;
    installForegroundRefresh(client, target, () => now);

    turn("hidden");
    now += AWAY_MS;
    turn("visible");

    expect(client.getQueryState(follows)?.isInvalidated).toBe(true);
    expect(client.getQueryState(preview)?.isInvalidated).toBe(false);
  });

  it("stops listening when it is taken down", () => {
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
    const { target, turn, listeners } = page();
    let now = 0;
    const stop = installForegroundRefresh(client, target, () => now);
    stop();
    expect(listeners.size).toBe(0);
    turn("hidden");
    now += AWAY_MS;
    turn("visible");
    expect(invalidate).not.toHaveBeenCalled();
  });
});
