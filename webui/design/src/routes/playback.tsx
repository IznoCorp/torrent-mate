// The two addresses of « Lecture »: the page, and one device's screen (lot 2's remote takes the second).
import { createElement, useState, type ReactElement } from "react";
import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { gatedScreen } from "../app/screen-gate";
import { DeviceScreen } from "../features/playback/device-screen";
import { RemoteWithdrawn } from "../features/playback/remote-withdrawn";
import { useRights } from "../lib/account";
import type { Right } from "../lib/rights";

export const playbackRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/playback",
  component: () => null,
});

// A TELEVISION'S REMOTE NAMES NOBODY and opens to the remote's right; a playback's detail names who watches, and
// the screen reads it only for who may see it.
const OPENS: Right[] = ["playback.view", "playback.command"];
const Gated = gatedScreen(() => "play", DeviceScreen, OPENS);

/**
 * The screen of one television: gated, and where its right is taken away while it is open, said in one sentence.
 *
 * @returns The screen.
 */
function DeviceRoute(): ReactElement {
  const rights = useRights();
  const held = rights.known && rights.holdsAny(OPENS);
  const [wasOpen, setWasOpen] = useState(false);
  if (held && !wasOpen) setWasOpen(true);
  return createElement(wasOpen && rights.known && !held ? RemoteWithdrawn : Gated);
}

export const playbackDeviceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/playback/$deviceId",
  component: DeviceRoute,
});
