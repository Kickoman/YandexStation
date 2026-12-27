"""Shared user-defined hub sounds. Only load a fixed, local YAML file."""

import asyncio
import logging
from pathlib import Path

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_admin_service
import yaml

from ..core.const import DOMAIN
from ..core.hub import PRESETS
from ..core.hub_sequence import SOUND_ID, Sequence, parse_sequence

_LOGGER = logging.getLogger(__name__)
LIBRARY_FILE = "yandex_hub_sounds.yaml"
MAX_BYTES = 65536


class _SoundLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError("Ссылки на YAML-якоря в библиотеке не поддерживаются.")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError(f"Повтор ключа в блоке со строки {node.start_mark.line + 1}.")
        return result


def read_library(path: Path) -> dict[str, Sequence]:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ValueError("Не удалось прочитать файл.") from exc
    if len(raw) > MAX_BYTES:
        raise ValueError("Размер файла превышает 64 КиБ.")
    try:
        data = yaml.load(raw, Loader=_SoundLoader)
    except (yaml.YAMLError, RecursionError, UnicodeError, OverflowError) as exc:
        mark = getattr(exc, "problem_mark", None)
        line = f" в строке {mark.line + 1}" if mark else ""
        raise ValueError(f"Ошибка YAML{line}.") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Укажите названия сигналов и их последовательности.")
    if len(data) > 128:
        raise ValueError("В библиотеке может быть не больше 128 сигналов.")
    sounds = {}
    for key, value in data.items():
        if not isinstance(key, str) or not SOUND_ID.fullmatch(key):
            raise ValueError("ID до 48 знаков должен начинаться с a–z и содержать только a–z, 0–9 и _.")
        if key in PRESETS or key in ("unknown", "unavailable", "sequence"):
            raise ValueError(f"ID {key} уже занят.")
        try:
            sound = parse_sequence(value)
            sound.expand()
        except ValueError as exc:
            raise ValueError(f"{key}. {exc}") from exc
        sounds[key] = sound
    return sounds


async def async_setup_hub_library(hass):
    path = Path(hass.config.path(LIBRARY_FILE))
    library = hass.data[DOMAIN]["hub_library"] = {}
    lock = asyncio.Lock()

    async def reload_library(call):
        async with lock:
            try:
                sounds = await hass.async_add_executor_job(read_library, path)
            except ValueError as exc:
                raise HomeAssistantError(f"{LIBRARY_FILE}. {exc}") from None
            # Keep the previous library intact until every entry validates.
            library.clear()
            library.update(sounds)
            for entry in hass.config_entries.async_entries(DOMAIN):
                quasar = hass.data[DOMAIN].get(entry.unique_id)
                for hub in getattr(quasar, "hubs", {}).values():
                    hub.dispatch_update("state", hub.values)

    try:
        await reload_library(None)
    except HomeAssistantError as exc:
        _LOGGER.warning("Пропускаем библиотеку звуков. %s", exc)
    async_register_admin_service(hass, DOMAIN, "reload_hub_sounds", reload_library)
