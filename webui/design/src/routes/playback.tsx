// The two addresses of « Lecture »: the page, and one device's screen (lot 2's remote takes the second).
import { createRoute } from "@tanstack/react-router";
import { rootRoute } from "../app/root-route";
import { gatedScreen } from "../app/screen-gate";
import { DeviceScreen } from "../features/playback/device-screen";
import { RemoteWithdrawn } from "../features/playback/remote-withdrawn";

export const playbackRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/playback",
  component: () => null,
});

export const playbackDeviceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/playback/$deviceId",
  // IT OPENS AS THE PAGE DOES: to who may see, or to the remote's right once the remote is on. A television's remote
  // names nobody; a playback's detail names who watches, and the screen reads it only for who may see it.
  component: gatedScreen(() => "play", DeviceScreen, undefined, RemoteWithdrawn),
});
