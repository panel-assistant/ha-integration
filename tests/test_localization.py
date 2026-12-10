"""Native translation loading without changing machine state or entity identity."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.translation import (
    async_get_translations,
    async_translate_state,
)
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.sensor import HaPaneldStatusSensor

TRANSLATIONS = (
    Path(__file__).parents[1] / "custom_components" / "panel_assistant" / "translations"
)
TRANSLATION_SAMPLES = {
    "pt-BR": (
        "Configurar um painel",
        "Status",
        "Online",
        "Atualização do Panel Assistant",
        "Não foi possível ler o estado de funcionamento do painel",
    ),
    "cs": (
        "Nastavit panel",
        "Stav",
        "Online",
        "Aktualizace Panel Assistant",
        "Nelze přečíst stav panelu",
    ),
    "en": (
        "Set up a panel",
        "Status",
        "Online",
        "Panel Assistant update",
        "Unable to read panel health",
    ),
    "de": (
        "Panel einrichten",
        "Status",
        "Online",
        "Panel Assistant-Aktualisierung",
        "Der Funktionsstatus des Panels konnte nicht gelesen werden",
    ),
    "es": (
        "Configurar un panel",
        "Estado",
        "En línea",
        "Actualización de Panel Assistant",
        "No se puede leer el estado del panel",
    ),
    "fr": (
        "Configurer un panneau",
        "État",
        "En ligne",
        "Mise à jour Panel Assistant",
        "Impossible de lire l'état du panneau",
    ),
    "it": (
        "Configura un pannello",
        "Stato",
        "Online",
        "Aggiornamento Panel Assistant",
        "Impossibile leggere lo stato di funzionamento del pannello",
    ),
    "zh-Hans": (
        "设置面板",
        "状态",
        "在线",
        "Panel Assistant 更新",
        "无法读取面板健康状态",
    ),
    "nl": (
        "Een paneel instellen",
        "Status",
        "Online",
        "Panel Assistant-update",
        "Kan de status van het paneel niet uitlezen",
    ),
    "pl": (
        "Skonfiguruj panel",
        "Status",
        "Online",
        "Aktualizacja Panel Assistant",
        "Nie można odczytać stanu panelu",
    ),
    "uk": (
        "Налаштувати панель",
        "Статус",
        "Онлайн",
        "Оновлення Panel Assistant",
        "Не вдається зчитати стан панелі",  # noqa: RUF001 -- genuine Ukrainian
    ),
    "sv": (
        "Konfigurera en panel",
        "Status",
        "Online",
        "Uppdatering av Panel Assistant",
        "Det gick inte att läsa panelens status",
    ),
    "da": (
        "Konfigurér et panel",
        "Status",
        "Online",
        "Opdatering til Panel Assistant",
        "Kunne ikke læse panelets status",
    ),
    "pt": (
        "Configurar um painel",
        "Estado",
        "Online",
        "Atualização do Panel Assistant",
        "Não foi possível consultar o estado do painel",
    ),
    "nb": (
        "Konfigurer et panel",
        "Status",
        "På nett",
        "Oppdatering av Panel Assistant",
        "Kunne ikke lese panelets helsestatus",
    ),
    "ro": (
        "Configurează un panou",
        "Stare",
        "Online",
        "Actualizare Panel Assistant",
        "Starea panoului nu a putut fi citită",
    ),
    "hu": (
        "Panel beállítása",
        "Állapot",
        "Online",
        "Panel Assistant frissítése",
        "Nem sikerült beolvasni a panel állapotát",
    ),
    "zh-Hant": (
        "設定面板",
        "狀態",
        "上線",
        "Panel Assistant 更新",
        "無法讀取面板的運作狀況",
    ),
    "fi": (
        "Ota paneeli käyttöön",
        "Tila",
        "Verkossa",
        "Panel Assistantin päivitys",
        "Paneelin toimintatilaa ei voitu lukea",
    ),
}


def _translation_cases(
    translations: Path = TRANSLATIONS,
    samples: dict[str, tuple[str, str, str, str, str]] = TRANSLATION_SAMPLES,
) -> list[tuple[str, str, str, str, str, str]]:
    shipped = sorted(path.stem for path in translations.glob("*.json"))
    assert set(samples) == set(shipped), (
        "runtime translation samples must exactly cover shipped locale files"
    )
    return [(language, *samples[language]) for language in shipped]


def test_runtime_translation_cases_reject_locale_coverage_drift(tmp_path: Path) -> None:
    """A catalogue or sample cannot be added without extending runtime coverage."""
    (tmp_path / "en.json").touch()
    (tmp_path / "de.json").touch()
    sample = ("setup", "status", "online", "update", "error")

    with pytest.raises(AssertionError, match="exactly cover"):
        _translation_cases(tmp_path, {"en": sample})
    with pytest.raises(AssertionError, match="exactly cover"):
        _translation_cases(tmp_path, {"en": sample, "de": sample, "fr": sample})


@pytest.mark.parametrize(
    (
        "language",
        "setup_title",
        "status_name",
        "online_state",
        "update_name",
        "health_error",
    ),
    _translation_cases(),
)
async def test_native_status_and_exception_translations(
    hass: HomeAssistant,
    language: str,
    setup_title: str,
    status_name: str,
    online_state: str,
    update_name: str,
    health_error: str,
) -> None:
    """Every shipped locale loads rather than using Home Assistant fallback."""
    hass.config.language = language
    assert await async_setup_component(hass, DOMAIN, {})
    config_strings = await async_get_translations(hass, language, "config", {DOMAIN})
    entity_strings = await async_get_translations(hass, language, "entity", {DOMAIN})
    error_strings = await async_get_translations(hass, language, "exceptions", {DOMAIN})
    assert (
        config_strings.get(
            f"component.{DOMAIN}.config.step.found_panel.menu_options.connect_found"
        )
        == {
            "en": "Connect to Home Assistant",
            "cs": "Připojit k Home Assistant",
            "pt-BR": "Conectar ao Home Assistant",
            "de": "Mit Home Assistant verbinden",
            "es": "Conectar a Home Assistant",
            "fr": "Connecter à Home Assistant",
            "it": "Collega a Home Assistant",
            "zh-Hans": "连接到 Home Assistant",
            "nl": "Verbind met Home Assistant",
            "pl": "Połącz z Home Assistant",
            "uk": "З’єднати з Home Assistant",  # noqa: RUF001 -- genuine Ukrainian
            "sv": "Anslut till Home Assistant",
            "da": "Forbind til Home Assistant",
            "pt": "Ligar ao Home Assistant",
            "nb": "Koble til Home Assistant",
            "ro": "Conectează la Home Assistant",
            "hu": "Csatlakozás a Home Assistanthoz",
            "zh-Hant": "連線至 Home Assistant",
            "fi": "Yhdistä Home Assistantiin",
        }[language]
    )
    sensor = HaPaneldStatusSensor(
        "stable-entry-id", HaPaneldDataUpdateCoordinator(hass, AsyncMock())
    )

    assert sensor.native_value == "online"
    assert sensor.unique_id == "stable-entry-id_status"
    assert sensor.translation_key == "status"
    assert sensor.device_class is None
    assert (
        config_strings.get(f"component.{DOMAIN}.config.step.user.title") == setup_title
    )
    assert (
        entity_strings.get(f"component.{DOMAIN}.entity.sensor.status.name")
        == status_name
    )
    assert (
        entity_strings.get(f"component.{DOMAIN}.entity.sensor.status.state.online")
        == online_state
    )
    assert (
        entity_strings.get(f"component.{DOMAIN}.entity.update.paneld_update.name")
        == update_name
    )
    assert (
        async_translate_state(
            hass,
            sensor.native_value,
            "sensor",
            DOMAIN,
            sensor.translation_key,
            sensor.device_class,
        )
        == online_state
    )
    for raw_state in (
        "connected",
        "restarting_update",
        "restarting_settings",
        "restarting_recovery",
        "restarting_reboot",
    ):
        assert (
            async_translate_state(
                hass,
                raw_state,
                "sensor",
                DOMAIN,
                sensor.translation_key,
                sensor.device_class,
            )
            == entity_strings[
                f"component.{DOMAIN}.entity.sensor.status.state.{raw_state}"
            ]
        )
    assert sensor.native_value == "online"
    assert (
        error_strings.get(f"component.{DOMAIN}.exceptions.health_update_failed.message")
        == health_error
    )
