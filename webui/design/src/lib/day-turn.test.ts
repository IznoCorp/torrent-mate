// A screen left open past midnight says the new day.
//
// WHAT MAKES THIS NON-VACUOUS. The reads are kept for ever and nothing else tells a page that the day turned: with no
// watch of it, neither the reads nor what is drawn for the day moves in any of these cases.
import { QueryClient } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { installDayTurn, useDay } from "./day-turn";

afterEach(() => void vi.useRealTimers());

const MINUTE = 60_000;

/** What a component that follows the day draws now. */
const drawnDay = () => renderToStaticMarkup(createElement(() => useDay()));

describe("the turn of the day", () => {
  it.each([
    // Summer time, winter time, and the night the clocks change, in Paris.
    { from: "2026-07-14T21:50:00Z", asleep: false, minutes: 9, turned: false },
    { from: "2026-07-14T21:50:00Z", asleep: false, minutes: 11, turned: true },
    { from: "2026-12-31T22:50:00Z", asleep: false, minutes: 9, turned: false },
    { from: "2026-12-31T22:50:00Z", asleep: false, minutes: 11, turned: true },
    { from: "2026-10-24T21:50:00Z", asleep: false, minutes: 11, turned: true },
    { from: "2026-12-31T09:00:00Z", asleep: false, minutes: 300, turned: false },
    // No timer runs while the phone sleeps: the return says it.
    { from: "2026-12-31T22:50:00Z", asleep: true, minutes: 480, turned: true },
    { from: "2026-12-31T09:00:00Z", asleep: true, minutes: 300, turned: false },
  ])("$minutes minutes after $from, asleep $asleep: turned $turned", ({ from, asleep, minutes, turned }) => {
    vi.useFakeTimers({ now: new Date(from) });
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
    const page = Object.assign(new EventTarget(), { visibilityState: "visible" as const });
    const stop = installDayTurn(client, page as unknown as Document);
    const before = drawnDay();

    if (asleep) {
      vi.setSystemTime(Date.parse(from) + minutes * MINUTE);
      page.dispatchEvent(new Event("visibilitychange"));
    } else vi.advanceTimersByTime(minutes * MINUTE);

    expect(drawnDay() !== before).toBe(turned);
    expect(invalidate).toHaveBeenCalledTimes(turned ? 1 : 0);
    if (turned) {
      // ONCE: the new day asks nothing more. Half an hour, short of the midnight of a machine set to UTC.
      vi.advanceTimersByTime(30 * MINUTE);
      expect(invalidate).toHaveBeenCalledTimes(1);
    }
    stop();
    expect(vi.getTimerCount()).toBe(0);
  });
});
