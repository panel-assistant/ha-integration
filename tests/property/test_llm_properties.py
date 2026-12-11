"""Property tests for the panel voice-command tools in ``llm.py``.

Covers ``PanelCommandTool``: its name and description, the argument schema it
builds for each command, and how ``async_call`` validates the arguments and
forwards them (with the conversation context) to the command runner.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.helpers import llm as ha_llm
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import llm
from custom_components.panel_assistant.const import DOMAIN

COMMANDS = sorted(llm.DESCRIPTIONS)
commands = st.sampled_from(COMMANDS)
text = st.text(max_size=30)
optional_text = st.none() | text


def _call(command, tool_args, language, device_id, assistant, result):
    tool = llm.PanelCommandTool(command)
    ctx = SimpleNamespace(language=language, device_id=device_id, assistant=assistant)
    run = AsyncMock(return_value=result)
    with patch.object(llm, "async_run_command", run):
        out = asyncio.run(
            tool.async_call(None, SimpleNamespace(tool_args=tool_args), ctx)
        )
    return out, run


@given(commands)
def test_name_and_description_follow_the_command(command):
    """Tools carry the domain prefix and the command's description.

    Promised by the module docstring (``panel_assistant__`` prefix) and
    ``PanelCommandTool.__init__``.
    """
    tool = llm.PanelCommandTool(command)
    assert tool.name == f"{DOMAIN}__{command}"
    assert tool.description == llm.DESCRIPTIONS[command]


@given(commands, optional_text)
def test_panel_is_always_optional(command, panel):
    """The ``panel`` argument is optional on every command.

    Promised by the PANEL description in ``llm.py``: leave it out to act on
    the panel the user is speaking to.
    """
    tool = llm.PanelCommandTool(command)
    base = {"page": "Home"} if command == "show_page" else {}
    assert tool.parameters(dict(base)) == base
    if panel is not None:
        with_panel = {**base, "panel": panel}
        assert tool.parameters(dict(with_panel)) == with_panel


@given(text)
def test_page_required_only_for_show_page(page):
    """Only ``show_page`` takes (and requires) a ``page`` argument.

    Promised by ``PanelCommandTool.__init__``, which adds the required field
    for ``show_page`` alone.
    """
    for command in COMMANDS:
        schema = llm.PanelCommandTool(command).parameters
        if command == "show_page":
            with pytest.raises(vol.Invalid):
                schema({})
            assert schema({"page": page}) == {"page": page}
        else:
            assert schema({}) == {}
            with pytest.raises(vol.Invalid):
                schema({"page": page})


@given(
    commands,
    optional_text,
    optional_text,
    optional_text,
    text,
    st.booleans(),
    text,
)
def test_async_call_forwards_context_and_wraps_reply(
    command, panel, language, device_id, page_value, done, speech
):
    """The runner gets the command, context and arguments; the reply is wrapped.

    Promised by ``PanelCommandTool.async_call``: runs the command for the
    panel that heard the request and returns ``success`` and ``speech``.
    """
    args = {}
    if command == "show_page":
        args["page"] = page_value
    if panel is not None:
        args["panel"] = panel
    out, run = _call(command, args, language, device_id, "assist", (done, speech))
    # Home Assistant 2026.11 and later take a ToolResult; 2026.8 takes the dict.
    tool_result = getattr(ha_llm, "ToolResult", None)
    if tool_result is not None:
        assert isinstance(out, tool_result)
        assert out.error is False
        out = out.data
    assert out == {"success": done, "speech": speech}
    run.assert_awaited_once()
    assert run.await_args.args[1] == command
    assert run.await_args.kwargs == {
        "language": language,
        "device_id": device_id,
        "page": args.get("page"),
        "panel": panel,
        "assistant": "assist",
    }


@given(optional_text)
def test_invalid_arguments_run_nothing(panel):
    """A ``show_page`` call without a page is refused and runs no command.

    Promised by the comment in ``PanelCommandTool.async_call``: arguments are
    validated against the schema there because Home Assistant does not.
    """
    args = {} if panel is None else {"panel": panel}
    run = AsyncMock(return_value=(True, ""))
    with patch.object(llm, "async_run_command", run):
        tool = llm.PanelCommandTool("show_page")
        with pytest.raises(vol.Invalid):
            asyncio.run(
                tool.async_call(
                    None,
                    SimpleNamespace(tool_args=args),
                    SimpleNamespace(language="en", device_id=None, assistant=None),
                )
            )
    run.assert_not_awaited()
