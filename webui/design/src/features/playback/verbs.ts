// The verbs of « Lecture », declared to the tap registry. They show; nothing here writes anything.
import { registerVerb } from "../../lib/verbs";
import { panel, redraw, replaceAddress, screens } from "../../lib/shell-doors";
import { go } from "../../lib/navigate";
import { sharedQueryClient } from "../../lib/query-client";
import { store, writeUiState } from "../../lib/store-access";
import { closeThenApply } from "../../ui/pill-select";
import { playbacksQuery, type Now } from "./queries";
import "./panels";
import "./remote-panels";

/** A new list starts from its top. */
function backToTheTop(): void {
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
}

/* A TAB IS A SETTING OF THE PAGE, never an arrival: its address replaces the entry it is on. */
registerVerb("playback-tab", (tab) => {
  store.write({ playTab: tab });
  backToTheTop();
  redraw();
  replaceAddress?.();
});

registerVerb("playback-filter", (which) => panel.produce("playback-filter", which));

registerVerb("playback-choose", (chosen) => closeThenApply(() => {
  const [which, value = ""] = chosen.split(":");
  if (which === "person") store.write({ playPerson: value });
  else if (which === "period") store.write({ playPeriod: value });
  else if (which === "kind") store.write({ playKind: value });
  else store.write({ playDevice: value });
  backToTheTop();
  redraw();
  replaceAddress?.();
}));

// A PLAYBACK OPENS ITS DEVICE'S SCREEN; one whose device Plex does not name has none.
// Where the detail stands beside the list, a row is shown there; on a phone it opens.
const beside = (element: Element) => element.closest('[data-split="beside"]') !== null;

registerVerb("playback-open", (playId, element) => {
  if (beside(element)) return writeUiState({ playChosen: playId });
  const device = sharedQueryClient?.getQueryData<Now>(playbacksQuery.queryKey)
    ?.playbacks.find((one) => one.playId === playId)?.device;
  if (device) go({ to: "/playback/$deviceId", params: { deviceId: String(device.id) } });
});

registerVerb("playback-viewing", (id, element) => {
  if (beside(element)) return writeUiState({ playViewing: Number(id) });
  panel.produce("playback-viewing", id);
});

registerVerb("playback-sheet", (address, element) => {
  const [kind, provider, id] = address.split(":");
  const { title = "", poster = null } = element.dataset;
  screens.mediaSheet(title, { title, poster, ids: { [provider]: id }, kind });
});
