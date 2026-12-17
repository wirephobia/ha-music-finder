"""Music Finder: per-account playlists, search, play and queue on top of Music Assistant."""

from __future__ import annotations

import logging
import time
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.const import Platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

MEDIA_TYPES = ["track", "artist", "album", "playlist"]


def _mass_entry(hass: HomeAssistant) -> ConfigEntry:
    for entry in hass.config_entries.async_entries("music_assistant"):
        if getattr(entry, "runtime_data", None) is not None:
            return entry
    raise HomeAssistantError("Music Assistant isn't loaded")


async def _cmd(hass: HomeAssistant, command: str, **kwargs: Any) -> Any:
    mass = _mass_entry(hass).runtime_data.mass
    return await mass.send_command(command, **kwargs)


def _image(obj: Any) -> str | None:
    """The best picture URL of an item: one that also works away from home."""
    if not isinstance(obj, dict):
        return None
    found: list[dict[str, Any]] = []
    img = obj.get("image")
    if isinstance(img, str) and img:
        return img
    if isinstance(img, dict):
        found.append(img)
    found.extend((obj.get("metadata") or {}).get("images") or [])
    for key in ("media_item", "album"):
        sub = obj.get(key)
        if isinstance(sub, dict):
            pic = _image(sub)
            if pic:
                found.append({"path": pic, "remotely_accessible": pic.startswith("https")})
    best = None
    for pic in found:
        path = pic.get("path") if isinstance(pic, dict) else None
        if not path or not str(path).startswith("http"):
            continue
        if pic.get("type", "thumb") not in ("thumb", None):
            continue
        if pic.get("remotely_accessible") or str(path).startswith("https"):
            return path
        best = best or path
    return best


def _account_uri(item: dict[str, Any], account: str | None) -> str:
    """The item's URI on the chosen account, so it plays with that login."""
    uri = item.get("uri", "")
    if not account:
        return uri
    for mapping in item.get("provider_mappings") or []:
        if mapping.get("provider_instance") == account:
            return f"{account}://{item.get('media_type')}/{mapping.get('item_id')}"
    prefix, sep, rest = uri.partition("://")
    if sep and prefix.split("--")[0] == account.split("--")[0] and prefix != "library":
        return f"{account}://{rest}"
    return uri


def _artists(item: dict[str, Any]) -> str:
    return ", ".join(a.get("name", "") for a in item.get("artists") or [] if a.get("name"))


def _slim(item: dict[str, Any], account: str | None = None) -> dict[str, Any]:
    out = {
        "name": item.get("name"),
        "media_type": item.get("media_type"),
        "uri": _account_uri(item, account),
        "image": _image(item),
    }
    if item.get("artists"):
        out["artist"] = _artists(item)
    if item.get("owner"):
        out["owner"] = item["owner"]
    if isinstance(item.get("album"), dict) and item["album"].get("name"):
        out["album"] = item["album"]["name"]
    return out


def _ma_entity(hass: HomeAssistant, entity_id: str) -> str:
    """The Music Assistant twin of a speaker entity (matched by name)."""
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    if entry and entry.platform == "music_assistant":
        return entity_id
    state = hass.states.get(entity_id)
    if state is None:
        raise HomeAssistantError(f"Unknown speaker {entity_id}")
    for candidate in registry.entities.values():
        if candidate.platform != "music_assistant" or candidate.domain != "media_player":
            continue
        other = hass.states.get(candidate.entity_id)
        if other and other.name == state.name:
            return candidate.entity_id
    raise HomeAssistantError(f"Music Assistant doesn't know {state.name}")


def _player_id(hass: HomeAssistant, ma_entity: str) -> str:
    entry = er.async_get(hass).async_get(ma_entity)
    if entry is None:
        raise HomeAssistantError(f"Unknown speaker {ma_entity}")
    return entry.unique_id


def _queue_id(hass: HomeAssistant, ma_entity: str) -> str:
    state = hass.states.get(ma_entity)
    return (state and state.attributes.get("active_queue")) or _player_id(hass, ma_entity)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Register the actions."""
    data = hass.data.setdefault(DOMAIN, {})
    names: dict[str, str] = data.setdefault("names", {})
    # What each speaker (by its own entity id) was started on, for the dashboards
    shown: dict[str, str] = data.setdefault("shown", {})
    unsub: list = []
    since: dict[str, float] = {}

    def publish() -> None:
        if sensor := data.get("sensor"):
            sensor.set_names(shown)

    def watch() -> None:
        for undo in unsub:
            undo()
        unsub.clear()
        if shown:
            unsub.append(async_track_state_change_event(hass, list(shown), forget))

    async def forget(event) -> None:
        # Something else is playing (Sonos favourite, TV, Spotify app): drop the name
        if time.monotonic() - since.get(event.data["entity_id"], 0) < 30:
            return  # Sonos takes a few seconds to report the new music
        new = event.data.get("new_state")
        attrs = new.attributes if new else {}
        if new is None or attrs.get("media_playlist") != "Music Assistant" or new.state in ("idle", "off", "unavailable"):
            if new is not None and new.state == "paused" and attrs.get("media_playlist") == "Music Assistant":
                return
            if shown.pop(event.data["entity_id"], None) is not None:
                publish()
                watch()

    async def accounts(call: ServiceCall) -> ServiceResponse:
        providers = await _cmd(hass, "providers")
        return {
            "accounts": [
                {"id": p.get("instance_id"), "name": p.get("name"), "domain": p.get("domain")}
                for p in providers
                if p.get("type") == "music" and p.get("available") and p.get("domain") not in ("builtin",)
            ]
        }

    async def playlists(call: ServiceCall) -> ServiceResponse:
        account = call.data["account"]
        items = await _cmd(
            hass, "music/playlists/library_items", provider=account, limit=500, order_by="name"
        )
        return {"playlists": [_slim(i, account) for i in items or []]}

    async def search(call: ServiceCall) -> ServiceResponse:
        account = call.data.get("account")
        result = await _cmd(
            hass,
            "music/search",
            search_query=call.data["query"],
            media_types=MEDIA_TYPES,
            limit=call.data.get("limit", 5),
        )
        return {
            f"{kind}s": [_slim(i, account) for i in (result or {}).get(f"{kind}s") or []]
            for kind in MEDIA_TYPES
        }

    async def play(call: ServiceCall) -> None:
        ma_entity = _ma_entity(hass, call.data["entity_id"])
        player = _player_id(hass, ma_entity)
        await _cmd(
            hass,
            "player_queues/play_media",
            queue_id=player,
            media=[call.data["uri"]],
            option=call.data.get("enqueue", "replace"),
        )
        if call.data.get("name") and call.data.get("enqueue", "replace") in ("replace", "play"):
            names[player] = call.data["name"]
            shown[call.data["entity_id"]] = call.data["name"]
            since[call.data["entity_id"]] = time.monotonic()
            publish()
            watch()

    async def queue(call: ServiceCall) -> ServiceResponse:
        ma_entity = _ma_entity(hass, call.data["entity_id"])
        queue_id = _queue_id(hass, ma_entity)
        info = await _cmd(hass, "player_queues/get", queue_id=queue_id)
        if not info:
            return {"active": False}
        index = info.get("current_index") or 0
        limit = call.data.get("limit", 20)
        upcoming = []
        if limit:
            items = await _cmd(
                hass, "player_queues/items", queue_id=queue_id, limit=limit, offset=index + 1
            )
            for pos, item in enumerate(items or [], start=index + 1):
                media = item.get("media_item") or {}
                upcoming.append(
                    {
                        "index": pos,
                        "name": media.get("name") or item.get("name"),
                        "artist": _artists(media),
                        "image": _image(item),
                        "uri": media.get("uri"),
                        "item_id": item.get("queue_item_id"),
                    }
                )
        current = info.get("current_item") or {}
        return {
            "active": bool(info.get("active")),
            "entity_id": ma_entity,
            "queue_id": queue_id,
            "playing_from": names.get(queue_id) or names.get(_player_id(hass, ma_entity)),
            "current_index": index,
            "total": info.get("items"),
            "shuffle": info.get("shuffle_enabled"),
            "current": {
                "name": (current.get("media_item") or {}).get("name") or current.get("name"),
                "artist": _artists(current.get("media_item") or {}),
                "image": _image(current),
            },
            "upcoming": upcoming,
        }

    async def play_index(call: ServiceCall) -> None:
        ma_entity = _ma_entity(hass, call.data["entity_id"])
        await _cmd(
            hass, "player_queues/play_index", queue_id=_queue_id(hass, ma_entity), index=int(call.data["index"])
        )

    async def remove(call: ServiceCall) -> None:
        # Take songs out of the queue (by queue item id), e.g. ones on the music exclude list
        ma_entity = _ma_entity(hass, call.data["entity_id"])
        queue_id = _queue_id(hass, ma_entity)
        for item_id in call.data["item_ids"]:
            try:
                await _cmd(hass, "player_queues/delete_item", queue_id=queue_id, item_id_or_index=item_id)
            except Exception as err:  # noqa: BLE001 - one bad item shouldn't stop the rest
                _LOGGER.warning("Couldn't remove %s from the queue: %s", item_id, err)

    hass.services.async_register(DOMAIN, "accounts", accounts, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(
        DOMAIN, "playlists", playlists, vol.Schema({vol.Required("account"): cv.string}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, "search", search,
        vol.Schema({
            vol.Required("query"): cv.string,
            vol.Optional("account"): cv.string,
            vol.Optional("limit", default=5): vol.All(vol.Coerce(int), vol.Range(1, 25)),
        }),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, "play", play,
        vol.Schema({
            vol.Required("entity_id"): cv.entity_id,
            vol.Required("uri"): cv.string,
            vol.Optional("name"): cv.string,
            vol.Optional("enqueue", default="replace"): vol.In(["replace", "play", "next", "add"]),
        }),
    )
    hass.services.async_register(
        DOMAIN, "queue", queue,
        vol.Schema({
            vol.Required("entity_id"): cv.entity_id,
            vol.Optional("limit", default=20): vol.All(vol.Coerce(int), vol.Range(0, 500)),
        }),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, "play_index", play_index,
        vol.Schema({vol.Required("entity_id"): cv.entity_id, vol.Required("index"): vol.Coerce(int)}),
    )
    hass.services.async_register(
        DOMAIN, "remove", remove,
        vol.Schema({vol.Required("entity_id"): cv.entity_id, vol.Required("item_ids"): vol.All(cv.ensure_list, [cv.string])}),
    )
    entry.async_on_unload(lambda: [undo() for undo in unsub])
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR])
    publish()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    for name in ("accounts", "playlists", "search", "play", "queue", "play_index", "remove"):
        hass.services.async_remove(DOMAIN, name)
    return await hass.config_entries.async_unload_platforms(entry, [Platform.SENSOR])
