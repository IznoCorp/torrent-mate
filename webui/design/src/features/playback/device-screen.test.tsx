// One device's screen for an account that commands the remote and does not see what plays: at an address where no
// player of the remote stands, it says so. The read of what plays is never asked of it, and the screen stood on
// « Reading… » for ever.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { DeviceScreen } from "./device-screen";

const televisions = vi.hoisted(() => ({ reading: false }));
vi.mock("@tanstack/react-query", () => ({ useQuery: () => ({ isError: false, data: undefined, dataUpdatedAt: 0 }) }));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ deviceId: "7" }) }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: (right: string) => right === "playback.command" }) }));
vi.mock("../../lib/desktop", () => ({ useDesktop: () => false }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("./parts", () => ({ useNow: () => 0 }));
vi.mock("./queries", () => ({ playbacksQuery: {} }));
vi.mock("./detail", () => ({ PlaybackDetail: () => null }));
vi.mock("./remote-view", () => ({ RemoteView: () => null, ScreenMore: () => null, useTelevision: () => undefined }));
vi.mock("./use-remote", () => ({ useTelevisions: () => televisions }));

describe("a device's screen for who commands and does not see what plays", () => {
  it("says no player is at the address once the players are read", () => {
    const html = renderToStaticMarkup(createElement(DeviceScreen));

    expect(html).toContain('data-part="playback/no-device"');
    expect(html.replaceAll("&#x27;", "'")).toContain(i18next.t("screens.playback.noDevice"));
    expect(html).not.toContain('data-part="surface/reading"');
  });

  it("reads while the players are still being read", () => {
    televisions.reading = true;

    const html = renderToStaticMarkup(createElement(DeviceScreen));

    expect(html).toContain('data-part="surface/reading"');
    expect(html).not.toContain('data-part="playback/no-device"');
  });
});
