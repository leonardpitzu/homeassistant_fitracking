"""Regression tests for the config and options flows."""

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.fitracking.config_flow import ConfigFlow, OptionsFlowHandler
from custom_components.fitracking.const import DOMAIN, ENTRY_TITLE


def test_options_flow_does_not_override_init():
    """OptionsFlow.config_entry is read-only from HA 2024.11 (upstream issue #113)."""
    assert "__init__" not in vars(OptionsFlowHandler)


def test_reauth_is_implemented():
    """The coordinator raises ConfigEntryAuthFailed, which starts a reauth flow.

    Without these steps Home Assistant would fail that flow with UnknownStep.
    """
    assert hasattr(ConfigFlow, "async_step_reauth")
    assert hasattr(ConfigFlow, "async_step_reauth_confirm")


async def test_a_new_entry_is_not_titled_with_the_email(hass):
    """Home Assistant quotes the title in its warnings; the email stays out of them."""
    with patch("custom_components.fitracking.config_flow._async_check_credentials"):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": "me@example.com", "password": "secret", "polling": "30"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == ENTRY_TITLE
    assert result["result"].unique_id == "me@example.com"
