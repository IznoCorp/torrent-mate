// What the remote's surfaces read: whether the remote is offered at all, the televisions, one television's state and
// the place it has reached.
import { useEffect, useState, useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { useRights } from "../../lib/account";
import { readCondition, subscribeToCondition } from "../../lib/relay-condition";
import { remoteDevicesQuery, remoteQuery } from "./remote-queries";
import { observe } from "./remote-session";

type Device = Schemas["RemoteDevice"];

/** The televisions, and whether anything of the remote is drawn. */
export type Televisions = {
  /** The account holds `playback.command` AND the server has something to command, or has had. */
  on: boolean;
  everReady: boolean;
  devices: Device[];
};

/**
 * The televisions of the remote.
 *
 * WHILE THE REMOTE IS OFF the server lists nothing and says none was ever ready: nothing of it is drawn anywhere.
 *
 * @returns Them, and whether the remote is drawn.
 */
export function useTelevisions(): Televisions {
  const held = useRights().holds("playback.command");
  const read = useQuery({ ...remoteDevicesQuery, enabled: held });
  const devices = held ? read.data?.devices ?? [] : [];
  const everReady = held && read.data?.everReady === true;
  return { on: devices.length > 0 || everReady, everReady, devices };
}

/**
 * The television a surface commands: the one last chosen on this device, else one that plays, else a ready one.
 *
 * @param devices The televisions.
 * @param stored The one last chosen, or null.
 * @returns It, or undefined where none is listed.
 */
export function televisionOf(devices: readonly Device[], stored: number | null): Device | undefined {
  const ready = devices.filter((one) => one.state === "ready");
  return devices.find((one) => one.device.id === stored && one.state !== "outdated")
    ?? ready.find((one) => one.playing) ?? ready[0] ?? devices[0];
}

/**
 * Where a playback stands now.
 *
 * @param now What the television said.
 * @param readAt When it was read, milliseconds.
 * @param clock The instant asked about, milliseconds.
 * @returns Milliseconds from the start, never past the end.
 */
export function placeAt(now: Remote["now"], readAt: number, clock: number): number {
  if (!now) return 0;
  const moved = now.state === "playing" ? Math.max(0, clock - readAt) : 0;
  const place = now.positionMs + moved;
  return now.durationMs == null ? place : Math.min(place, now.durationMs);
}

/** Whether the interface has lost the server. */
export const useLost = (): boolean =>
  useSyncExternalStore(subscribeToCondition, readCondition, readCondition).condition === "lost";

/**
 * One television's remote, observed, with the place it has reached, once a second.
 *
 * @param deviceId The television, or null for none.
 * @returns Its remote, the place, the instant and the connection.
 */
export function useRemote(deviceId: number | null) {
  const read = useQuery({ ...remoteQuery(deviceId ?? 0), enabled: deviceId !== null });
  const lost = useLost();
  const [clock, setClock] = useState(() => Date.now());
  useEffect(() => {
    if (lost) return;
    const timer = setInterval(() => setClock(Date.now()), 500);
    return () => clearInterval(timer);
  }, [lost]);
  useEffect(() => {
    if (deviceId !== null && read.data) observe(deviceId, read.data);
  }, [deviceId, read.data]);
  const instant = lost ? read.dataUpdatedAt : Math.max(clock, read.dataUpdatedAt);
  return { remote: read.data, read, lost, clock: instant, at: placeAt(read.data?.now, read.dataUpdatedAt, instant) };
}
