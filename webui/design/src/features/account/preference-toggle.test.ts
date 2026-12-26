// A notification's switch moves at the tap, and waits for its write before it can be tapped again.
//
// WHAT MAKES THIS NON-VACUOUS. The toggle is run as the switch runs it over a write the test holds open. Two
// taps sent two writes that could land in either order, so the switch could end showing the opposite of what
// the server kept.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

const net = vi.hoisted(() => ({
  sent: [] as { address: string; body: unknown }[],
  open: [] as { resolve: (answer: unknown) => void; reject: (failure: unknown) => void }[],
  toasts: [] as string[],
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => net.toasts.push(message) },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: (_method: string, address: string, body: unknown) => {
    net.sent.push({ address, body });
    return new Promise((resolve, reject) => { net.open.push({ resolve, reject }); });
  },
}));

const { PREFERENCES_KEY, preferenceAct, togglePreference } = await import("./preference-toggle");
const { flightOf, forgetFlights } = await import("../../lib/acts-in-flight");

const TYPE = "system.disk_full";
type Held = { preferences: { type: string; enabled: boolean }[] };

/** Lets every promise chained so far run. */
const settled = async () => { for (let turn = 0; turn < 10; turn += 1) await Promise.resolve(); };

let client: QueryClient;

beforeEach(() => {
  net.sent.length = 0;
  net.open.length = 0;
  net.toasts.length = 0;
  forgetFlights();
  client = new QueryClient();
  client.setQueryData(PREFERENCES_KEY, { preferences: [{ type: TYPE, enabled: true }] });
  vi.spyOn(client, "invalidateQueries").mockResolvedValue();
});

describe("a notification's switch, while its write is out", () => {
  it("shows the choice at once, is in flight, and a second tap sends nothing", async () => {
    void togglePreference(client, TYPE as never, false, "refused");
    void togglePreference(client, TYPE as never, true, "refused");

    expect(net.sent).toEqual([{ address: `/api/v1/notifications/preferences/${TYPE}`, body: { enabled: false } }]);
    expect(client.getQueryData<Held>(PREFERENCES_KEY)!.preferences[0].enabled).toBe(false);
    expect(flightOf(preferenceAct(TYPE as never))).toBeDefined();

    net.open[0].resolve(undefined);
    await settled();
    expect(flightOf(preferenceAct(TYPE as never))).toBeUndefined();
    expect(net.toasts).toEqual([]);
  });

  it("is given back, the refusal said and the list read again, when the server refuses", async () => {
    void togglePreference(client, TYPE as never, false, "refused");
    net.open[0].reject({ status: 403 });
    await settled();

    expect(net.toasts).toEqual(["refused"]);
    expect(client.invalidateQueries).toHaveBeenCalled();
    expect(flightOf(preferenceAct(TYPE as never))).toBeUndefined();
  });
});
