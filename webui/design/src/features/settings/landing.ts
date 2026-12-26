// LANDING ON ONE SETTING — « Ouvrir le plafond de taille », from a card a cost limit of the configuration refused.
//
// The door names the setting by its KEY, never by its file: a deployment may move a key from one file to another,
// and the catalogue served says which one holds it now.
import { fillLandingDoor, followLink, panel, toast } from "../../lib/shell-doors";
import { quietWhenCancelled, sharedQueryClient } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import i18next from "i18next";
import { flattenSettings, settingIdentifier } from "./catalog";
import { settingsQuery } from "./queries";

/** The page Réglages is, as the navigation names it. */
const SETTINGS_PAGE = "cfg";

/**
 * Opens one setting's panel once the catalogue has answered.
 *
 * @param key The setting's key, as the configuration spells it.
 */
async function openSettingWhenRead(key: string): Promise<void> {
  let setting;
  try {
    setting = flattenSettings(await sharedQueryClient?.ensureQueryData(settingsQuery) ?? [])
      .find((one) => one.key === key);
  } catch (failure) {
    quietWhenCancelled(failure);
    return;
  }
  // A SETTING THIS INSTANCE DOES NOT SERVE IS SAID: the page stands, and the tap is not silent.
  if (setting === undefined) return void toast?.show({ message: i18next.t("screens.settings.settingNotServed") });
  panel.produce("setting", settingIdentifier(setting));
}

fillLandingDoor((page, dial) => {
  if (page === SETTINGS_PAGE && dial) void openSettingWhenRead(dial);
});

registerVerb("open-setting", (key) => followLink?.(SETTINGS_PAGE, key));
