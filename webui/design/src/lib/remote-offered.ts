// The televisions of the remote, for the frame too: it may not import a feature, and the strip stands on every page.
import { queryOptions } from "@tanstack/react-query";
import type { Schemas } from "./contract-schemas";
import { read } from "./query-client";
import { REMOTE_KEY } from "./query-keys";

/** The televisions of the remote, and whether one has ever taken commands here. */
export type Devices = { devices: Schemas["RemoteDevice"][]; everReady: boolean };

/** The televisions. */
export const remoteDevicesQuery = queryOptions({
  queryKey: REMOTE_KEY,
  queryFn: () => read<Devices>(REMOTE_KEY[0]),
});
