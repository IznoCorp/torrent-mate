// ENTER IN THE YEAR FIELD sends the year, as a tap on the panel's own act does: it was read by nobody, and what was
// typed stayed in the field. The act pressed is the button the panel drew for that journey, held while it is out.
import type { ReactElement, ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", async (original) => ({
  ...(await original<typeof import("react-i18next")>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));

const { rendererFor } = await import("../../ui/panel/contract");
await import("./panel-film-year");

type Field = { onKeyDown?: (event: { key: string }) => void };

/** The year field of a journey, as the panel draws it. */
function field(journeyId: string): Field {
  const drawn = rendererFor("filmYear")!({ type: "filmYear", journeyId } as never) as ReactElement<{ block: unknown }>;
  const label = (drawn.type as (props: unknown) => ReactElement<{ children: ReactNode[] }>)(drawn.props);
  return (label.props.children.at(-1) as ReactElement<Field>).props;
}

afterEach(() => vi.unstubAllGlobals());

describe("a key in the year field", () => {
  it.each([["Enter", 1], ["1", 0], ["Tab", 0]])("« %s » taps the journey's own act %i time(s)", (key, taps) => {
    const click = vi.fn();
    const asked: string[] = [];
    vi.stubGlobal("CSS", { escape: (value: string) => value });
    vi.stubGlobal("document", { querySelector: (selector: string) => (asked.push(selector), { click }) });

    field("journey-41").onKeyDown?.({ key });

    expect(click).toHaveBeenCalledTimes(taps);
    expect(asked).toEqual(taps === 0 ? [] : ['#sheetin [data-journey-year][data-journey-id="journey-41"]']);
  });
});
