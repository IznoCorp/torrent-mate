"""K5 P6 — the tracker alert threshold, the upload flag and the public FCM web config.

``alert_threshold`` lives in ``tracker.providers.<name>.economy`` (default 1.2 for every
tracker, an explicit ``null`` switches the alert off), ``accepts_uploads`` on the provider,
and ``push.fcm.web`` carries the PWA's public Firebase values. All three are inert: nothing
outside ``conf/`` reads them yet.
"""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from personalscraper.conf.loader import load_config_dir
from personalscraper.conf.models.api_config import (
    DEFAULT_ALERT_THRESHOLD,
    FcmWebConfig,
    PushConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
    alert_threshold_of,
)
from personalscraper.conf.models.config import Config
from tests.conf.test_example_config import EXAMPLE_DIR


def _economy(**extra: object) -> TrackerEconomyConfig:
    """Build a valid economy block, with ``extra`` merged on top.

    Args:
        extra: Fields added to the minimal valid block.

    Returns:
        The validated economy block.
    """
    return TrackerEconomyConfig.model_validate({"target_ratio": 2.0, "min_seed_time": "72h", **extra})


class TestAlertThreshold:
    """``alert_threshold_of`` resolves the O-5 A rule."""

    def test_default_is_one_point_two(self) -> None:
        """An economy block with no key resolves to the 1.2 default."""
        assert DEFAULT_ALERT_THRESHOLD == 1.2
        assert _economy().alert_threshold == 1.2
        assert alert_threshold_of(TrackerProviderConfig(economy=_economy())) == 1.2

    def test_no_economy_block_resolves_to_the_default(self) -> None:
        """A tracker with no economy block still alerts under 1.2 (O-5 A)."""
        assert alert_threshold_of(TrackerProviderConfig()) == 1.2

    def test_custom_value_is_returned(self) -> None:
        """A custom value in the economy block wins over the default."""
        assert alert_threshold_of(TrackerProviderConfig(economy=_economy(alert_threshold=1.5))) == 1.5

    def test_explicit_null_switches_the_alert_off(self) -> None:
        """An explicit ``null`` resolves to ``None``, apart from the absent key."""
        economy = _economy(alert_threshold=None)
        assert economy.alert_threshold is None
        assert "alert_threshold" in economy.model_fields_set
        assert "alert_threshold" not in _economy().model_fields_set
        assert alert_threshold_of(TrackerProviderConfig(economy=economy)) is None

    def test_zero_is_accepted(self) -> None:
        """Zero is a legal threshold (the alert never fires)."""
        assert _economy(alert_threshold=0).alert_threshold == 0

    @pytest.mark.parametrize("bad", [-0.1, -1, math.inf, -math.inf, math.nan])
    def test_negative_or_non_finite_is_refused(self, bad: float) -> None:
        """A negative, infinite or NaN threshold fails validation."""
        with pytest.raises(ValidationError, match="alert_threshold"):
            _economy(alert_threshold=bad)


class TestAcceptsUploads:
    """``accepts_uploads`` is an opt-in provider flag."""

    def test_defaults_to_false(self) -> None:
        """A provider accepts no upload unless it says so."""
        assert TrackerProviderConfig().accepts_uploads is False

    def test_can_be_enabled(self) -> None:
        """The flag is settable."""
        assert TrackerProviderConfig(accepts_uploads=True).accepts_uploads is True


class TestPushFcmWeb:
    """``push.fcm.web`` holds the PWA's public Firebase values, all optional."""

    def test_absent_is_none(self) -> None:
        """No ``push`` key at all: ``push.fcm.web`` is ``None``."""
        assert PushConfig().fcm.web is None
        assert Config.model_fields["push"].get_default(call_default_factory=True).fcm.web is None

    def test_example_carries_empty_values(self) -> None:
        """The example's block loads with six empty values, none of them a secret."""
        web = load_config_dir(EXAMPLE_DIR).push.fcm.web
        assert web is not None
        assert set(web.model_dump().values()) == {""}

    def test_every_field_is_optional(self) -> None:
        """An empty block loads, every value ``None``."""
        web = FcmWebConfig()
        assert web.model_dump() == {
            "api_key": None,
            "auth_domain": None,
            "project_id": None,
            "messaging_sender_id": None,
            "app_id": None,
            "vapid_key": None,
        }

    def test_values_round_trip(self) -> None:
        """The six public values are kept as given."""
        values = {
            "api_key": "k",
            "auth_domain": "x.example",
            "project_id": "p",
            "messaging_sender_id": "123",
            "app_id": "1:123:web:abc",
            "vapid_key": "v",
        }
        assert FcmWebConfig(**values).model_dump() == values

    def test_unknown_key_is_refused(self) -> None:
        """A typo in the block fails loud, like every config model."""
        with pytest.raises(ValidationError):
            FcmWebConfig(apikey="k")  # type: ignore[call-arg]


class TestExample:
    """``config.example`` carries the new keys and still loads."""

    def test_example_loads_with_the_new_keys(self) -> None:
        """The example loads; the default threshold applies and no provider accepts uploads."""
        config = load_config_dir(EXAMPLE_DIR)
        assert isinstance(config, Config)
        for provider in config.tracker.providers.values():
            assert alert_threshold_of(provider) == 1.2
            assert provider.accepts_uploads is False

    def test_example_documents_the_new_keys(self) -> None:
        """The example files mention the threshold, the upload flag and the public FCM block."""
        tracker = (EXAMPLE_DIR / "tracker.json5").read_text()
        notify = (EXAMPLE_DIR / "notify.json5").read_text()
        assert "alert_threshold" in tracker
        assert "accepts_uploads" in tracker
        assert "fcm" in notify
        assert "public" in notify.lower()
