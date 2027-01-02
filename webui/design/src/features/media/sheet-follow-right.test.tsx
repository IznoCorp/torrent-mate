// A sheet says of a follow only what its reader can know: a guest, who may neither ask for a medium nor see what
// others asked, read « Suivi inactif » of a medium that is followed.
import { createElement, type ComponentProps } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const account = vi.hoisted(() => ({ rights: [] as string[] }));

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({
    known: true, id: "guest", forbidden: [], holds: (right: string) => account.rights.includes(right),
    holdsAny: (rights: string[]) => rights.some((right) => account.rights.includes(right)),
  }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));

const { MediaDetails } = await import("./media-details");

type Props = ComponentProps<typeof MediaDetails>;

/** The words of the sheet's « Informations » and actions, of a film held. */
function sheet(): string {
  const props: Partial<Props> = {
    title: "The Quiet Tin Orchard", isFilm: true, owns: true, followed: false, standing: "inactive",
    prov: { tmdb: 424242 }, inFlight: false, identified: true, pauses: [], journeys: null,
    metadataRefreshedAt: null,
  };
  return renderToStaticMarkup(createElement(MediaDetails, props as Props));
}

describe("the follow a sheet says", () => {
  beforeEach(async () => { await i18next.changeLanguage("fr"); });

  it("is not said to an account that has none to see", () => {
    account.rights = ["library.read"];

    expect(sheet()).not.toContain(`>${i18next.t("screens.media.follow")}<`);
    expect(sheet()).not.toContain(i18next.t("states.inactive"));
  });

  it.each(["acquisition.request", "acquisition.follow", "acquisition.see.others"])("is said under %s", (right) => {
    account.rights = ["library.read", right];

    expect(sheet()).toContain(`>${i18next.t("screens.media.follow")}<`);
    expect(sheet()).toContain(i18next.t("states.inactive"));
  });
});

describe("the foot of a sheet that offers this account no act", () => {
  it("draws no rule over nothing", () => {
    account.rights = ["library.read"];

    expect(sheet()).toMatch(/class="[^"]*not-has-\[&gt;\*\]:hidden[^"]*" data-part="sheet\/actions"/);
  });
});
