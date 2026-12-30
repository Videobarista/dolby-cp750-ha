"""Switch entities for the Dolby CP750: mute, preset enables, dialnorm, surround boost."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Cp750ConfigEntry
from .const import KEY_MUTE, PRESET_INPUTS
from .coordinator import Cp750Coordinator
from .entity import Cp750ProtocolEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class Cp750SwitchDescription(SwitchEntityDescription):
    """Describes an on/off parameter."""

    parameter: str
    on_value: str = "1"
    off_value: str = "0"


SWITCHES: tuple[Cp750SwitchDescription, ...] = (
    Cp750SwitchDescription(key="mute", parameter=KEY_MUTE, translation_key="mute"),
    *(
        Cp750SwitchDescription(
            key=f"fader_preset_{suffix}_enable",
            parameter=f"cp750.sys.fader_preset_{suffix}_enable",
            translation_key=f"fader_preset_{source}_enable",
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        )
        for suffix, source in PRESET_INPUTS.items()
    ),
    *(
        # "n_a" (no Dolby Digital signal) makes the switch unavailable.
        Cp750SwitchDescription(
            key=f"dolby_digital_dialnorm_{number}",
            parameter=f"cp750.sys.dolby_digital_dialnorm_{number}",
            translation_key=f"dialnorm_dig_{number}",
            on_value="on",
            off_value="off",
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        )
        for number in (1, 2, 3, 4)
    ),
    Cp750SwitchDescription(
        key="surround_boost",
        parameter="cp750.sys.surround_boost",
        translation_key="surround_boost",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    Cp750SwitchDescription(
        key="surround_boost_a",
        parameter="cp750.sys.surround_boost_a",
        translation_key="surround_boost_analog",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Cp750ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch entities."""
    coordinator = entry.runtime_data
    async_add_entities(Cp750Switch(coordinator, description) for description in SWITCHES)


class Cp750Switch(Cp750ProtocolEntity, SwitchEntity):
    """A CP750 parameter that is 0 or 1."""

    entity_description: Cp750SwitchDescription

    def __init__(self, coordinator: Cp750Coordinator, description: Cp750SwitchDescription) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, description.key, description.parameter)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Available only while the unit reports on or off.

        Dialnorm reports ``n_a`` without a Dolby Digital signal; the switch is
        unavailable then instead of showing a guessed position.
        """
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        """Return the state; None for other values (such as n_a)."""
        raw = self.raw_value
        if raw is None:
            return None
        value = raw.lower()
        description = self.entity_description
        if value == description.on_value:
            return True
        if value == description.off_value:
            return False
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the parameter on."""
        description = self.entity_description
        await self.coordinator.async_set(description.parameter, description.on_value)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the parameter off."""
        description = self.entity_description
        await self.coordinator.async_set(description.parameter, description.off_value)
