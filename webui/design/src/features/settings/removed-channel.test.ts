// THE SETTINGS OFFER NOTHING OF A CHANNEL THE ENGINE NO LONGER HAS. The engine's
// Telegram sender is deleted: a switch or a key still listed for it would be a
// control that changes nothing.

import { describe, expect, it } from "vitest";

import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";
import SECRETS from "../../mocks/seeds/secrets.json";
import SETTINGS from "../../mocks/seeds/settings.json";

describe("the removed Telegram channel", () => {
  it("is named by no setting, secret or subject", () => {
    const offered = JSON.stringify([SETTINGS, SECRETS, FR.settings.subjects, EN.settings.subjects]);
    expect(offered).not.toMatch(/telegram/i);
  });
});
