"""Config flow: nothing to ask, Music Assistant must just be set up."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class MusicFinderConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single-step setup."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if not self.hass.config_entries.async_entries("music_assistant"):
            return self.async_abort(reason="no_music_assistant")
        if user_input is not None:
            return self.async_create_entry(title="Music Finder", data={})
        return self.async_show_form(step_id="user")
