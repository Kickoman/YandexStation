"""Shared user-defined hub sounds. Only load a fixed, local YAML file."""

import asyncio
import logging
from uuid import uuid4
from pathlib import Path

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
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
        validate_id(key)
        try:
            sound = parse_sequence(value)
            sound.expand()
        except ValueError as exc:
            raise ValueError(f"{key}. {exc}") from exc
        sounds[key] = sound
    return sounds


def validate_id(key):
    if not isinstance(key, str) or not SOUND_ID.fullmatch(key):
        raise ValueError("ID до 48 знаков должен начинаться с a–z и содержать только a–z, 0–9 и _.")
    if key in PRESETS or key in ("unknown", "unavailable", "sequence"):
        raise ValueError(f"ID {key} уже занят.")


def compile_sound(record):
    if not isinstance(record, dict) or record.keys() != {"name", "steps", "repeat"}:
        raise ValueError("Нужны название, последовательность и число проигрываний.")
    name = record["name"]
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise ValueError("Введите название длиной до 80 символов.")
    if not isinstance(record["steps"], list):
        raise ValueError("Ожидается список шагов.")
    source = parse_sequence(record["steps"])
    return Sequence(source.expand(record["repeat"]), source.trailing_ms)


class HubLibrary:
    """Combine read-only YAML and editable HA records without replacing hub references."""

    def __init__(self, hass):
        self.hass = hass
        self.store = Store(hass, 1, f"{DOMAIN}.hub_sounds")
        self.lock = asyncio.Lock()
        self.sounds = {}
        self.yaml = {}
        self.records = {}
        self.saved = {}
        self.revision = uuid4().hex
        self.read_only = False

    def _publish(self):
        self.revision = uuid4().hex
        self.sounds.clear()
        self.sounds.update(self.yaml)
        self.sounds.update(self.saved)
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            quasar = self.hass.data[DOMAIN].get(entry.unique_id)
            for hub in getattr(quasar, "hubs", {}).values():
                hub.dispatch_update("state", hub.values)

    async def load(self):
        try:
            records = await self.store.async_load()
            if records is not None:
                if not isinstance(records, dict):
                    raise ValueError("Неверный формат хранилища.")
                for key in records:
                    validate_id(key)
                self.saved = {key: compile_sound(v) for key, v in records.items()}
                self.records = records
        except (ValueError, HomeAssistantError, OSError) as exc:
            self.read_only = True
            _LOGGER.error("Не удалось загрузить сохранённые сигналы. %s", exc)
        self._publish()

    async def reload_yaml(self, call=None):
        path = Path(self.hass.config.path(LIBRARY_FILE))
        async with self.lock:
            try:
                sounds = await self.hass.async_add_executor_job(read_library, path)
                if overlap := sounds.keys() & self.records.keys():
                    raise ValueError(f"ID {min(overlap)} уже занят в редакторе.")
            except ValueError as exc:
                raise HomeAssistantError(f"{LIBRARY_FILE}. {exc}") from None
            self.yaml = sounds
            self._publish()

    async def change(self, action, key, revision, record=None):
        async with self.lock:
            if self.read_only:
                raise ValueError("Хранилище недоступно для записи.")
            if revision != self.revision:
                raise ValueError("Библиотека изменилась. Обновите список перед сохранением.")
            validate_id(key)
            if key in self.yaml:
                raise ValueError("Этот ID занят в YAML. Выберите другой.")
            if action == "create":
                if key in self.records:
                    raise ValueError("Этот ID уже занят.")
                if len(self.records) >= 128:
                    raise ValueError("Достигнут предел в 128 пользовательских сигналов.")
            elif action not in ("update", "delete") or key not in self.records:
                raise ValueError("Выберите сигнал из раздела «Мои».")
            records, saved = self.records.copy(), self.saved.copy()
            if action == "delete":
                records.pop(key)
                saved.pop(key)
            else:
                saved[key] = compile_sound(record)
                records[key] = record
            await self.store.async_save(records)
            self.records, self.saved = records, saved
            self._publish()


async def async_setup_hub_library(hass):
    editor = hass.data[DOMAIN]["sound_editor"] = HubLibrary(hass)
    hass.data[DOMAIN]["hub_library"] = editor.sounds
    await editor.load()
    try:
        await editor.reload_yaml()
    except HomeAssistantError as exc:
        _LOGGER.warning("Пропускаем библиотеку звуков. %s", exc)
    async_register_admin_service(hass, DOMAIN, "reload_hub_sounds", editor.reload_yaml)
