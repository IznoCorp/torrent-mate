// The two addresses of « Lecture »: the page, and one device's screen (lot 2's remote takes the second).
import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { gatedScreen } from "../app/screen-gate";
import { DeviceScreen } from "../features/playback/device-screen";

export const playbackRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/playback",
  component: () => null,
});

export const playbackDeviceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/playback/$deviceId",
  // A PLAYBACK'S DETAIL NAMES WHO WATCHES: the remote's right alone does not open it.
  component: gatedScreen(() => "play", DeviceScreen, ["playback.view"]),
});
