// WHETHER THE REMOTE HAS EVER HAD A TELEVISION TO COMMAND, for the frame: an account holding `playback.command` without
// `playback.view` gets « Lecture » only once it has. The read stands here because the frame may not import a feature.
import { useSyncExternalStore } from "react";
import { queryOptions } from "@tanstack/react-query";
import { useRights } from "./account";
import type { Schemas } from "./contract-schemas";
import { read, sharedQueryClient } from "./query-client";
import { REMOTE_KEY } from "./query-keys";

/** The televisions of the remote, and whether one has ever taken commands here. */
export type Devices = { devices: Schemas["RemoteDevice"][]; everReady: boolean };

/** The televisions. */
export const remoteDevicesQuery = queryOptions({
  queryKey: REMOTE_KEY,
  queryFn: () => read<Devices>(REMOTE_KEY[0]),
});

/** Whether one was ever ready, as far as the cache knows now. */
export const remoteEverReady = (): boolean =>
  sharedQueryClient?.getQueryData<Devices>(REMOTE_KEY)?.everReady === true;

const follow = (onChange: () => void): (() => void) =>
  sharedQueryClient?.getQueryCache().subscribe((event) => {
    if (event.query.queryKey[0] === REMOTE_KEY[0]) onChange();
  }) ?? (() => undefined);

const known = (): boolean | undefined => {
  const state = sharedQueryClient?.getQueryState<Devices>(REMOTE_KEY);
  if (!sharedQueryClient || state?.status === "error") return false;
  return state?.data?.everReady;
};

/**
 * The same, followed: a surface that draws pages by right draws again when it moves. It asks nothing: the strip, which
 * the frame mounts on every page, reads the televisions.
 *
 * @returns It, or undefined while the account that may command has not been answered.
 */
export function useRemoteEverReady(): boolean | undefined {
  const held = useRights().holds("playback.command");
  const everReady = useSyncExternalStore(follow, known, known);
  return held ? everReady : false;
}
