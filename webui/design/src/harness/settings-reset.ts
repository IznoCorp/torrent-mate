// Every named state starts the settings screen from the same place.
//
// The pending edits, the rubric one is in, the search and the two banners are
// all working state, and a measurement must not inherit the one before it. The
// restart the layer says is owed is reset with them, through the mock layer's
// own driving surface — which is why this lives with the driver and not in the
// feature: the product never resets itself to a measured start.
import { SETTINGS_STATE } from "../features/settings/state";
import { sayRestartUnderWay } from "../lib/restart-under-way";
import { forgetDrafts } from "../lib/screen-draft";

/** Puts the settings working state, and the layer's owed restart, back to rest. */
export function resetSettings(): void {
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.topic = null;
  SETTINGS_STATE.q = "";
  window.__mocks?.setRestartRequired(false);
  SETTINGS_STATE.conflict = false;
  SETTINGS_STATE.conflictFiles = [];
  SETTINGS_STATE.digests.clear();
  SETTINGS_STATE.sent.clear();
  SETTINGS_STATE.saving = null;
  SETTINGS_STATE.restarting = false;
  sayRestartUnderWay(false);
  SETTINGS_STATE.writingSecrets.clear();
  SETTINGS_STATE.refused.clear();
  SETTINGS_STATE.adding = null;
  SETTINGS_STATE.draft = null;
  forgetDrafts();
}
