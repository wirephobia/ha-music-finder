"""One sensor whose attributes say what each speaker is playing from (by its entity id)."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    sensor = PlayingFromSensor()
    hass.data[DOMAIN]["sensor"] = sensor
    async_add_entities([sensor])


class PlayingFromSensor(SensorEntity):
    """State: how many speakers have a name; attributes: entity_id -> name."""

    _attr_has_entity_name = False
    _attr_name = "Music Finder playing from"
    _attr_unique_id = "music_finder_playing_from"
    _attr_icon = "mdi:playlist-music"
    _attr_should_poll = False

    def __init__(self) -> None:
        self._names: dict[str, str] = {}

    @property
    def native_value(self) -> int:
        return len(self._names)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return dict(self._names)

    @callback
    def set_names(self, names: dict[str, str]) -> None:
        self._names = dict(names)
        if self.hass:
            self.async_write_ha_state()
