// What the remote reads. Refreshed by the events of `live.ts`; nothing here asks on a timer.
import { queryOptions } from "@tanstack/react-query";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { REMOTE_KEY } from "../../lib/query-keys";

export { remoteDevicesQuery, type Devices } from "../../lib/remote-offered";

/** What « continue » would start on a television. */
export type Resume = { season?: number | null; episode?: number | null; positionMs?: number | null };

/** One television's remote. */
export const remoteQuery = (deviceId: number) => queryOptions({
  queryKey: [...REMOTE_KEY, String(deviceId)] as const,
  queryFn: () => read<Remote>(`${REMOTE_KEY[0]}/${deviceId}`),
});

/** Where « continue » would start a medium on a television. */
export const resumeQuery = (deviceId: number, medium: Schemas["MediaRef"], kind: "movie" | "show") => queryOptions({
  queryKey: [...REMOTE_KEY, String(deviceId), "resume", medium.provider, medium.providerId, kind] as const,
  queryFn: () => read<Resume>(`${REMOTE_KEY[0]}/${deviceId}/resume`, new URLSearchParams({
    provider: medium.provider, providerId: medium.providerId, kind,
  })),
});
