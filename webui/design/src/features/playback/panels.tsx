// The panels of « Lecture »: the choices a filter's pill raises, and a viewing's detail on a phone.
//
// NO ADDRESS: a filter is a setting of the page, and a viewing is read off the list on screen.
import i18next from "i18next";
import { useTranslation } from "react-i18next";
import type { InfiniteData } from "@tanstack/react-query";
import type { Schemas } from "../../lib/contract-schemas";
import { store } from "../../lib/store-access";
import { CHOICES_STAND, registerBlock, registerProducer, type Choice, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { choicesDescriptor } from "../../ui/pill-select";
import { ViewingDetail } from "./detail";
import { choicesQuery, filtersOf, latestQuery, viewingsQuery, type Choices, type Page } from "./queries";
import { nameOf, subOf, titleOf } from "./words";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    viewing: { viewing: Schemas["Viewing"] };
  }
}

const say = (key: string) => i18next.t(`screens.playback.${key}`);

/** The periods a history may be read over, in days; empty for all of it. */
const PERIODS = ["", "7", "30", "365"] as const;
const KINDS = ["", "movie", "episode"] as const;

/** The choices of one filter, the one in force checked. */
function filterPanel(which: string, cache: PanelCache): PanelDescriptor | null {
  const filters = filtersOf(store.read().state);
  const choices = cache.held<Choices>(choicesQuery.queryKey);
  const choice = (value: string, text: string, current: string, hint?: string): Choice =>
    ({ text, ...(hint ? { hint } : {}), checked: current === value, target: { "playback-choose": `${which}:${value}` } });
  let options: Choice[];
  if (which === "period") options = PERIODS.map((days) => choice(days, say(`period.${days || "all"}`), filters.period));
  else if (which === "kind") options = KINDS.map((kind) => choice(kind, say(`kind.${kind || "all"}`), filters.kind));
  else if (choices === undefined) return null;
  else if (which === "device") {
    options = [choice("", say("allDevices"), filters.device),
      ...choices.devices.map((one) => choice(String(one.id), one.name, filters.device))];
  } else {
    // THE HOME FIRST, THEN THOSE OUTSIDE IT, said beside each.
    const people = [...choices.people].sort((a, b) => Number(a.circle === "friend") - Number(b.circle === "friend") || Number(b.me) - Number(a.me));
    options = [choice("", say("allPeople"), filters.person),
      ...people.map((one) => choice(String(one.id), nameOf(one), filters.person, one.circle === "friend" ? say("outsideHome") : undefined))];
  }
  return choicesDescriptor(say(`filter.${which}`), say("filter.meta"), options);
}

/** A viewing, found among what the lists have read. */
function held(id: number, cache: PanelCache): Schemas["Viewing"] | undefined {
  const pages = cache.held<InfiniteData<Page>>(viewingsQuery(filtersOf(store.read().state)).queryKey)?.pages ?? [];
  const latest = cache.held<Page>(latestQuery.queryKey)?.viewings ?? [];
  return [...pages.flatMap((page) => page.viewings), ...latest].find((one) => one.id === id);
}

function viewingPanel(subject: string, cache: PanelCache): PanelDescriptor | null {
  const viewing = held(Number(subject), cache);
  if (viewing === undefined) return null;
  return { title: titleOf(viewing.played), meta: subOf(viewing.played), blocs: [{ type: "viewing", viewing }] };
}

/** The detail, without its own head: the panel draws the title. */
function ViewingBlock({ viewing }: { viewing: Schemas["Viewing"] }) {
  useTranslation();
  return <ViewingDetail viewing={viewing} bare />;
}

registerBlock("viewing", (block) => <ViewingBlock viewing={block.viewing} />);
registerProducer("playback-filter", {
  followsEvents: false, because: CHOICES_STAND,
  produce: filterPanel,
  needs: () => [{ queryKey: choicesQuery.queryKey, queryFn: choicesQuery.queryFn as () => Promise<unknown>, right: "playback.view" }],
});
registerProducer("playback-viewing", {
  followsEvents: false, because: "a viewing written is not changed by what plays next",
  produce: viewingPanel,
});
