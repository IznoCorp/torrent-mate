// « Compte » drew the push service's address and the application's start asked for it: the same read, twice at once.
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

const reads = vi.hoisted(() => [] as string[]);
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  read: async (address: string) => {
    reads.push(address);
    return address.endsWith("/web-config") ? { web: null } : { id: "ada" };
  },
}));

const { installPushRefresh } = await import("./push-device");
const { pushConfigurationQuery } = await import("./push-queries");

describe("the push service's address", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("is read once by the start and by the page that shows it", async () => {
    vi.stubGlobal("__DESIGN_HOST__", true);
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
    installPushRefresh(client);
    const stop = new QueryObserver(client, pushConfigurationQuery).subscribe(() => undefined);
    await vi.waitFor(() => expect(client.isFetching()).toBe(0));
    await new Promise((resolve) => setTimeout(resolve, 0));
    stop();

    expect(reads.filter((one) => one.endsWith("/web-config"))).toEqual(["/api/v1/notifications/web-config"]);
  });
});
