"""The supervisor's listener is built only where viewings are recorded and a token serves more than the sign-in."""

from __future__ import annotations

import pytest

from personalscraper.app.composition import playback_listener
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus


@pytest.mark.parametrize(("record", "token", "built"), [(True, "t", True), (False, "t", False), (True, "", False)])
def test_the_listener_exists_only_where_it_has_something_to_do(
    test_config: Config, record: bool, token: str, built: bool
) -> None:
    """Building it asks Plex nothing."""
    config = test_config.model_copy(update={"playback": test_config.playback.model_copy(update={"record": record})})
    settings = Settings(_env_file=None, plex_url="http://plex.invalid", plex_token=token)  # type: ignore[call-arg]

    assert (playback_listener(config, settings, EventBus()) is not None) is built
