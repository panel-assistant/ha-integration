"""Wake clips a panel hands to Panel Assistant, and the sidebar ops that read them."""

import io
import json
import os
import struct
import zipfile
from base64 import b64encode
from dataclasses import dataclass, field
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import wake_clips
from custom_components.panel_assistant.blob import (
    BLOB_LIFETIME_SECONDS,
    async_get_blobs,
)
from custom_components.panel_assistant.const import DOMAIN
from tests.test_transport import WsClientFactory, _hello, _receive, _send
from tests.test_transport import entry as entry

from .patch_bindings import patch_everywhere

CLIP = "9f0c3e5a1b7d4c2e8a6f0b1c2d3e4f5a"
OTHER = "f" * 32


def _wav(data: bytes = b"\x01\x00" * 1600, **fields: int) -> bytes:
    values = {"channels": 1, "rate": 16_000, "bits": 16} | fields
    return (
        struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(data),
            b"WAVE",
            b"fmt ",
            16,
            1,
            values["channels"],
            values["rate"],
            values["rate"] * 2,
            2,
            values["bits"],
            b"data",
            len(data),
        )
        + data
    )


def _report(token: str, clip: str = CLIP, wav: bytes | None = None, **changes: Any):
    """A report's frame: the clip's metadata, never its audio."""
    wav = _wav() if wav is None else wav
    message = {
        "type": "panel_assistant/report_wake_clip",
        "session": token,
        "clip": clip,
        "recorded_at": "2026-12-03T14:05:12.345Z",
        "wake_word": "okay_nabu",
        "phrase": "Okay Nabu",
        "score": 0.97,
        "cutoff": 0.9,
        "command_followed": True,
        "version_code": 2930,
        "sha256": sha256(wav).hexdigest(),
        "bytes": len(wav),
    }
    message.update(changes)
    return message


def _root(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(".cache", DOMAIN, "wake_clips"))


@dataclass
class Panel:
    """A panel granted wake clips: its socket, its HTTP client and its session."""

    ws: Any
    http: Any
    session: str
    # Every frame the panel sent or received, to check none carries audio.
    frames: list[dict[str, Any]] = field(default_factory=list)

    async def send(self, message: dict[str, Any]) -> dict[str, Any]:
        self.frames.append(message)
        answer = await _send(self.ws, message)
        while answer["type"] != "result":  # the session's own events come first
            self.frames.append(answer)
            answer = await _receive(self.ws)
        self.frames.append(answer)
        return answer

    async def hand_over(
        self,
        clip: str = CLIP,
        wav: bytes | None = None,
        *,
        body: bytes | None = None,
        put: bool = True,
        **changes: Any,
    ) -> dict[str, Any]:
        """Report, upload and report again as a panel does; an early answer ends it.

        ``body`` uploads other bytes than the report describes.
        """
        wav = _wav() if wav is None else wav
        offer = await self.send(_report(self.session, clip, wav, **changes))
        if not offer["success"] or "upload" not in offer["result"]:
            return offer
        upload = offer["result"]["upload"]
        assert upload.startswith("/api/panel_assistant/blob/"), offer
        if put:
            answer = await self.http.put(upload, data=wav if body is None else body)
            assert answer.status == 200, answer
        return await self.send(
            _report(self.session, clip, wav, upload=upload, **changes)
        )


@pytest.fixture
async def panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_access_token: str,
) -> Panel:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(client, _hello(wake_clips=1))
    assert hello["success"], hello
    assert hello["result"]["wake_clips"] == 1
    return Panel(
        client,
        await hass_client(hass_read_only_access_token),
        hello["result"]["session"],
    )


async def test_a_clip_is_stored_once_and_a_resend_is_a_duplicate(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Panel
) -> None:
    first = _wav()

    stored = await panel.hand_over(wav=first)

    assert stored["result"] == {"clip": CLIP, "stored": True}
    folder = _root(hass) / entry.entry_id
    record = json.loads((folder / f"{CLIP}.json").read_text())
    assert record["wake_word"] == "okay_nabu"
    assert record["command_followed"] is True
    assert "wav" not in record
    assert "upload" not in record

    # A resend, even with other bytes, keeps what was first stored and is
    # answered at once: no upload slot is opened for a clip already held.
    again = await panel.hand_over(wav=_wav(b"\x02\x00" * 10))

    assert again["result"] == {"clip": CLIP, "stored": True, "duplicate": True}
    assert async_get_blobs(hass)._transfers == {}
    assert sorted(p.name for p in folder.iterdir()) == [f"{CLIP}.json", f"{CLIP}.wav"]
    assert (folder / f"{CLIP}.wav").read_bytes() == first
    assert json.loads((folder / f"{CLIP}.json").read_text()) == record
    assert (folder / f"{CLIP}.wav").stat().st_mode & 0o777 == 0o600
    assert folder.stat().st_mode & 0o777 == 0o700


async def test_no_frame_carries_the_clip_audio(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Panel
) -> None:
    wav = _wav(bytes(range(256)) * 12)

    stored = await panel.hand_over(wav=wav)

    assert stored["result"] == {"clip": CLIP, "stored": True}
    assert (_root(hass) / entry.entry_id / f"{CLIP}.wav").read_bytes() == wav
    frames = json.dumps(panel.frames)
    assert b64encode(wav).decode() not in frames
    assert b64encode(wav[300:600]).decode() not in frames


@pytest.mark.parametrize(
    "offer",
    [
        pytest.param({}, id="not_offered"),
        pytest.param({"wake_clips": 2}, id="unknown_version"),
        pytest.param({"wake_clips": True}, id="boolean"),
    ],
)
async def test_a_session_without_the_grant_is_refused_and_nothing_is_kept(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    offer: dict[str, Any],
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(client, _hello(**offer))
    assert hello["success"], hello
    assert "wake_clips" not in hello["result"]

    answer = await _send(client, _report(hello["result"]["session"]))

    assert answer["error"]["code"] == "wake_clips_not_granted"
    assert not _root(hass).exists()


async def test_another_connection_cannot_use_the_session(
    hass: HomeAssistant,
    panel: Panel,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    other = await hass_ws_client(hass, hass_read_only_access_token)

    answer = await _send(other, _report(panel.session))

    assert answer["error"]["code"] == "session_unknown"
    assert not _root(hass).exists()


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"wav": b64encode(_wav()).decode()}, id="audio_in_the_frame"),
        pytest.param({"bytes": 44}, id="header_only"),
        pytest.param({"bytes": 96_045}, id="over_3_seconds"),
        pytest.param({"bytes": True}, id="bytes_boolean"),
        pytest.param({"bytes": None}, id="no_bytes"),
        pytest.param({"upload": 5}, id="upload_not_a_string"),
        pytest.param({"sha256": "0" * 63}, id="short_sha256"),
        pytest.param({"clip": "9F0C3E5A1B7D4C2E8A6F0B1C2D3E4F5A"}, id="clip_upper"),
        pytest.param({"clip": "../" + CLIP[3:]}, id="clip_path"),
        pytest.param({"recorded_at": "2026-12-03T15:05:12+01:00"}, id="not_utc"),
        pytest.param({"score": 1.5}, id="score_above_one"),
        pytest.param({"cutoff": True}, id="cutoff_boolean"),
        pytest.param({"wake_word": "w" * 65}, id="long_wake_word"),
        pytest.param({"phrase": "p" * 129}, id="long_phrase"),
        pytest.param({"command_followed": None}, id="no_command_followed"),
    ],
)
async def test_a_malformed_report_is_invalid_and_opens_no_upload(
    hass: HomeAssistant, panel: Panel, changes: dict[str, Any]
) -> None:
    answer = await panel.send({**_report(panel.session), **changes})

    assert answer["error"]["code"] == "wake_clip_invalid"
    assert not _root(hass).exists()


@pytest.mark.parametrize(
    ("wav", "changes", "body"),
    [
        pytest.param(_wav(), {}, _wav(b"\x02\x00" * 1600), id="other_bytes"),
        pytest.param(_wav(), {"sha256": "0" * 64}, None, id="sha_mismatch"),
        pytest.param(_wav(), {"bytes": len(_wav()) + 2}, None, id="size_mismatch"),
        pytest.param(_wav(channels=2), {}, None, id="stereo"),
        pytest.param(_wav(rate=8_000), {}, None, id="8_khz"),
        pytest.param(b"RIFF" + _wav()[4:-2], {}, None, id="truncated"),
        pytest.param(b"not a wav" + b"\x00" * 40, {}, None, id="not_wav"),
    ],
)
async def test_an_upload_that_is_not_the_reported_clip_is_invalid(
    hass: HomeAssistant,
    panel: Panel,
    wav: bytes,
    changes: dict[str, Any],
    body: bytes | None,
) -> None:
    answer = await panel.hand_over(wav=wav, body=body, **changes)

    assert answer["error"]["code"] == "wake_clip_invalid"
    assert not _root(hass).exists()
    # The slot went with the answer: the panel starts over.
    again = await panel.send(
        _report(panel.session, wav=wav, upload=panel.frames[-2]["upload"], **changes)
    )
    assert again["error"]["code"] == "wake_clip_store_failed"


@pytest.mark.parametrize(
    "change",
    [
        {"sha256": sha256(b"other").hexdigest()},
        {"phrase": "Replacement"},
        {"wake_word": "hey_jarvis"},
        {"score": 0.5},
        {"command_followed": False},
    ],
    ids=["sha256", "phrase", "wake_word", "score", "command_followed"],
)
async def test_a_clip_that_changed_between_its_reports_is_invalid(
    hass: HomeAssistant, panel: Panel, change: dict[str, Any]
) -> None:
    upload = (await panel.send(_report(panel.session)))["result"]["upload"]
    assert (await panel.http.put(upload, data=_wav())).status == 200

    answer = await panel.send(_report(panel.session, upload=upload, **change))

    assert answer["error"]["code"] == "wake_clip_invalid"
    assert not _root(hass).exists()


async def test_a_report_without_its_upload_fails_and_keeps_nothing(
    hass: HomeAssistant, panel: Panel
) -> None:
    replaced = (await panel.send(_report(panel.session)))["result"]["upload"]
    unsent = (await panel.send(_report(panel.session)))["result"]["upload"]
    with patch.object(wake_clips, "UPLOAD_WAIT_SECONDS", 0):
        no_put = await panel.send(_report(panel.session, upload=unsent))
    upload = (await panel.send(_report(panel.session)))["result"]["upload"]
    elsewhere = await panel.send(
        _report(panel.session, upload="/api/panel_assistant/blob/" + "A" * 43)
    )
    stale = await panel.send(_report(panel.session, upload=replaced))

    assert no_put["error"]["code"] == "wake_clip_store_failed"
    assert elsewhere["error"]["code"] == "wake_clip_store_failed"
    assert stale["error"]["code"] == "wake_clip_store_failed"
    assert not _root(hass).exists()
    # A new report replaced the first slot; neither stale path spent the live one.
    assert len(async_get_blobs(hass)._transfers) == 1
    assert (await panel.http.put(replaced, data=_wav())).status == 404
    assert (await panel.http.put(upload, data=_wav())).status == 200
    done = await panel.send(_report(panel.session, upload=upload))
    assert done["result"] == {"clip": CLIP, "stored": True}


async def test_the_largest_clip_and_integer_scores_are_accepted(
    panel: Panel,
) -> None:
    wav = _wav(b"\x00" * 96_000)

    answer = await panel.hand_over(wav=wav, score=1, cutoff=0)

    assert answer["result"] == {"clip": CLIP, "stored": True}
    assert len(wav) == 96_044


async def test_a_write_failure_answers_store_failed(
    hass: HomeAssistant, panel: Panel
) -> None:
    _root(hass).parent.mkdir(parents=True)
    _root(hass).write_text("a file where the folder belongs")

    answer = await panel.hand_over()

    assert answer["error"]["code"] == "wake_clip_store_failed"


async def test_the_oldest_clips_beyond_the_cap_are_deleted(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    clips = [f"{n:032x}" for n in range(5)]
    with patch.object(wake_clips, "MAX_CLIPS_PER_PANEL", 3):
        for clip in clips:
            freezer.tick(timedelta(seconds=1))
            answer = await panel.hand_over(clip)
            assert answer["success"], answer

    folder = _root(hass) / entry.entry_id
    assert sorted(p.stem for p in folder.glob("*.json")) == clips[2:]
    assert sorted(p.stem for p in folder.glob("*.wav")) == clips[2:]


async def test_the_clip_a_store_acknowledges_is_never_the_one_the_cap_deletes(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    # Equal and then earlier received_at values: the clock stood still, then went back.
    clips = ["f" * 32, "e" * 32, "d" * 32, "0" * 32]
    with patch.object(wake_clips, "MAX_CLIPS_PER_PANEL", 3):
        for n, clip in enumerate(clips):
            if n == 3:
                freezer.tick(timedelta(seconds=-5))
            answer = await panel.hand_over(clip)
            assert answer["result"]["stored"], answer
            assert (_root(hass) / entry.entry_id / f"{clip}.wav").exists(), clip

    assert len(list((_root(hass) / entry.entry_id).glob("*.json"))) == 3


async def test_an_upload_left_without_its_final_report_lets_go_of_its_audio(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Panel
) -> None:
    store = wake_clips.async_get_wake_clips(hass)
    upload = (await panel.send(_report(panel.session)))["result"]["upload"]
    assert (await panel.http.put(upload, data=_wav())).status == 200
    assert store._pending

    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=BLOB_LIFETIME_SECONDS + 1)
    )
    await hass.async_block_till_done()

    assert not store._pending, "the slot and the bytes put there are gone"
    assert not async_get_blobs(hass)._transfers
    assert not _root(hass).exists()


async def test_removing_a_panel_lets_go_of_its_open_upload(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Panel
) -> None:
    store = wake_clips.async_get_wake_clips(hass)
    upload = (await panel.send(_report(panel.session)))["result"]["upload"]
    assert (await panel.http.put(upload, data=_wav())).status == 200

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert not store._pending


async def test_one_clip_that_cannot_be_deleted_does_not_keep_the_rest(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    for clip in (CLIP, OTHER):
        await panel.hand_over(clip)
    freezer.tick(timedelta(days=31))
    unlink = Path.unlink

    def refuse_one(path: Path, missing_ok: bool = False) -> None:
        if path.name == f"{CLIP}.json":
            raise PermissionError("held open")
        unlink(path, missing_ok=missing_ok)

    with patch.object(Path, "unlink", refuse_one):
        await _daily_pass(hass)

    folder = _root(hass) / entry.entry_id
    assert (folder / f"{CLIP}.json").exists()
    assert not (folder / f"{OTHER}.json").exists()
    assert not (folder / f"{OTHER}.wav").exists()


async def test_a_store_the_cap_cannot_make_room_for_keeps_neither_answer_nor_clip(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    unlink = Path.unlink

    def refuse_oldest(path: Path, missing_ok: bool = False) -> None:
        if path.name == f"{CLIP}.json":
            raise PermissionError("held open")
        unlink(path, missing_ok=missing_ok)

    folder = _root(hass) / entry.entry_id
    with patch.object(wake_clips, "MAX_CLIPS_PER_PANEL", 1):
        await panel.hand_over(CLIP)
        freezer.tick(timedelta(seconds=1))
        with patch.object(Path, "unlink", refuse_oldest):
            failed = await panel.hand_over(OTHER)
            again = await panel.hand_over(OTHER)
        assert failed["error"]["code"] == "wake_clip_store_failed", failed
        assert again["error"]["code"] == "wake_clip_store_failed", again
        # The panel stays within its cap, through the next expiry pass too.
        held = [f"{CLIP}.json", f"{CLIP}.wav"]
        assert sorted(p.name for p in folder.iterdir()) == held
        await _daily_pass(hass)
        assert sorted(p.name for p in folder.iterdir()) == held

        resent = await panel.hand_over(OTHER)

    assert resent["result"] == {"clip": OTHER, "stored": True}
    assert sorted(p.name for p in folder.iterdir()) == [f"{OTHER}.json", f"{OTHER}.wav"]


async def _daily_pass(hass: HomeAssistant) -> None:
    """Let a day go by on expiry's own timer; no panel backup slot is involved."""
    async_fire_time_changed(hass, dt_util.utcnow() + wake_clips.EXPIRY_INTERVAL)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_the_daily_pass_deletes_clips_after_thirty_days(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    await panel.hand_over(CLIP)
    freezer.tick(timedelta(days=29))
    # Directly: the panel's HTTP access token has long expired by now.
    await wake_clips.async_get_wake_clips(hass).async_store(
        entry.entry_id, {"clip": OTHER}, _wav()
    )
    freezer.tick(timedelta(days=1, seconds=1))

    await _daily_pass(hass)

    folder = _root(hass) / entry.entry_id
    assert sorted(p.name for p in folder.iterdir()) == [f"{OTHER}.json", f"{OTHER}.wav"]


async def test_one_folder_that_cannot_be_cleared_does_not_stop_the_others(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    await panel.hand_over()
    other = MockConfigEntry(domain=DOMAIN, title="beta", data={})
    other.add_to_hass(hass)
    await wake_clips.async_get_wake_clips(hass).async_store(
        other.entry_id, {"clip": OTHER}, _wav()
    )
    freezer.tick(timedelta(days=31))
    broken, healthy = _root(hass) / entry.entry_id, _root(hass) / other.entry_id
    expire = wake_clips._expire

    def fail_on_broken(folder: Path, cutoff: Any) -> None:
        if folder == broken:
            raise PermissionError("unreadable folder")
        expire(folder, cutoff)

    with (
        patch.object(wake_clips, "_folders", return_value=[broken, healthy]),
        patch.object(wake_clips, "_expire", fail_on_broken),
    ):
        await _daily_pass(hass)

    assert (broken / f"{CLIP}.wav").exists()
    assert not (healthy / f"{OTHER}.wav").exists()


async def test_the_daily_pass_deletes_leftovers_of_an_interrupted_store(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Panel
) -> None:
    await panel.hand_over(CLIP)
    folder = _root(hass) / entry.entry_id
    old = (dt_util.utcnow() - timedelta(hours=2)).timestamp()
    fresh = (dt_util.utcnow() - timedelta(minutes=5)).timestamp()
    leftovers = {
        f"{OTHER}.wav": old,
        f".{OTHER}.json.partial": old,
        f".{'0' * 32}.wav.partial": fresh,
    }
    for name, mtime in leftovers.items():
        (folder / name).write_bytes(b"x")
        os.utime(folder / name, (mtime, mtime))
    # The kept clip is older than the leftovers: only an unpaired file goes.
    for name in (f"{CLIP}.json", f"{CLIP}.wav"):
        os.utime(folder / name, (old, old))

    await _daily_pass(hass)

    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [f"{CLIP}.json", f"{CLIP}.wav", f".{'0' * 32}.wav.partial"]
    )


async def test_a_resend_after_a_failed_directory_sync_finishes_the_store(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    real_sync = wake_clips._fsync_directory
    failures = [OSError("sync")]

    def sync(folder: Path) -> None:
        if failures:
            raise failures.pop()
        real_sync(folder)

    with patch.object(wake_clips, "MAX_CLIPS_PER_PANEL", 1):
        await panel.hand_over(CLIP)
        freezer.tick(timedelta(seconds=1))
        with patch.object(wake_clips, "_fsync_directory", sync):
            failed = await panel.hand_over(OTHER)
            resent = await panel.hand_over(OTHER)

    assert failed["error"]["code"] == "wake_clip_store_failed"
    assert resent["result"] == {"clip": OTHER, "stored": True, "duplicate": True}
    folder = _root(hass) / entry.entry_id
    assert sorted(p.name for p in folder.iterdir()) == [f"{OTHER}.json", f"{OTHER}.wav"]


async def test_the_daily_pass_deletes_a_folder_no_panel_owns(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Panel
) -> None:
    await panel.hand_over()
    orphan = _root(hass) / "0123456789abcdef0123456789abcdef"
    orphan.mkdir()
    (orphan / f"{CLIP}.wav").write_bytes(_wav())

    await _daily_pass(hass)

    assert [p.name for p in _root(hass).iterdir()] == [entry.entry_id]


async def test_a_store_for_a_removed_panel_recreates_nothing(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    store = wake_clips.async_get_wake_clips(hass)
    await hass.config_entries.async_remove(entry.entry_id)

    with pytest.raises(LookupError):
        await store.async_store(entry.entry_id, {"clip": CLIP}, _wav())

    assert not (_root(hass) / entry.entry_id).exists()


async def test_removing_a_panel_deletes_its_clips_and_the_last_deletes_all(
    hass: HomeAssistant, entry: MockConfigEntry, panel: Panel
) -> None:
    await panel.hand_over()
    other = MockConfigEntry(domain=DOMAIN, title="beta", data={})
    other.add_to_hass(hass)
    await wake_clips.async_get_wake_clips(hass).async_store(
        other.entry_id, {"clip": OTHER}, _wav()
    )

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert [p.name for p in _root(hass).iterdir()] == [other.entry_id]
    # A clip still in flight on the removed panel's session is not kept.
    late = await panel.send(_report(panel.session, "a" * 32))
    assert late["error"]["code"] == "session_unknown"
    assert [p.name for p in _root(hass).iterdir()] == [other.entry_id]

    await hass.config_entries.async_remove(other.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert not list(_root(hass).iterdir())


async def test_removing_the_last_panel_keeps_what_a_new_panel_stored_meanwhile(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    await panel.hand_over()
    store = wake_clips.async_get_wake_clips(hass)
    # The removal's background deletion waits on the removed panel's lock while a
    # replacement panel is set up and hands over a clip.
    async with store._lock(entry.entry_id):
        await hass.config_entries.async_remove(entry.entry_id)
        replacement = MockConfigEntry(
            domain=DOMAIN, title=entry.title, data=dict(entry.data)
        )
        replacement.add_to_hass(hass)
        assert await hass.config_entries.async_setup(replacement.entry_id)
        ws = await hass_ws_client(hass, hass_read_only_access_token)
        hello = await _send(ws, _hello(wake_clips=1))
        assert hello["success"], hello
        stored = await Panel(ws, panel.http, hello["result"]["session"]).hand_over(
            OTHER
        )
        assert stored["result"]["stored"]
    await hass.async_block_till_done(wait_background_tasks=True)

    assert [p.name for p in _root(hass).iterdir()] == [replacement.entry_id]
    assert (_root(hass) / replacement.entry_id / f"{OTHER}.wav").exists()


# --- the sidebar ------------------------------------------------------------------


async def _ui(client: Any, entry_id: str, op: str, **args: Any) -> dict[str, Any]:
    answer = await _send(
        client,
        {
            "type": "panel_assistant/ui",
            "entry_id": entry_id,
            "request": {"kind": "manage", "command_id": "c1", "op": op, "args": args},
        },
    )
    assert answer["success"], answer
    assert answer["result"]["command_id"] == "c1"
    return answer["result"]


async def test_the_sidebar_reads_and_deletes_clips_without_asking_the_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    panel: Panel,
    freezer: FrozenDateTimeFactory,
) -> None:
    clips = [f"{n:032x}" for n in range(3)]
    for clip in clips:
        freezer.tick(timedelta(seconds=1))
        await panel.hand_over(clip, wav=_wav(clip[-1].encode() * 2))
    admin = await hass_ws_client(hass)
    manage = AsyncMock()

    with patch_everywhere(
        "custom_components.panel_assistant.ui_relay.async_manage", manage
    ):
        page = await _ui(admin, entry.entry_id, "voice.wake_clips.list", limit=2)
        rest = await _ui(admin, entry.entry_id, "voice.wake_clips.list", offset=2)
        got = await _ui(admin, entry.entry_id, "voice.wake_clips.get", clip=clips[1])
        missing = await _ui(admin, entry.entry_id, "voice.wake_clips.get", clip=OTHER)
        too_many = await _ui(admin, entry.entry_id, "voice.wake_clips.list", limit=51)
        deleted = await _ui(
            admin, entry.entry_id, "voice.wake_clips.delete", clips=[clips[0], OTHER]
        )
        everything = await _ui(
            admin, entry.entry_id, "voice.wake_clips.delete", all=True
        )
        empty = await _ui(admin, entry.entry_id, "voice.wake_clips.list")
        link = await _ui(admin, entry.entry_id, "voice.wake_clips.download")

    manage.assert_not_called()
    assert page["outcome"] == "applied"
    assert page["result"]["count"] == 3
    assert page["result"]["bytes"] > 3 * 46
    assert [c["clip"] for c in page["result"]["clips"]] == [clips[2], clips[1]]
    assert page["result"]["clips"][0] == {
        "clip": clips[2],
        "recorded_at": "2026-12-03T14:05:12.345Z",
        "received_at": page["result"]["clips"][0]["received_at"],
        "wake_word": "okay_nabu",
        "phrase": "Okay Nabu",
        "score": 0.97,
        "cutoff": 0.9,
        "command_followed": True,
    }
    assert [c["clip"] for c in rest["result"]["clips"]] == [clips[0]]
    assert got["result"]["clip"] == clips[1]
    assert "wav" not in got["result"], "clip bytes never ride a logged frame"
    clip_path = f"/api/panel_assistant/wake_clips/{entry.entry_id}/{clips[1]}"
    assert got["result"]["url"].startswith(f"{clip_path}?authSig=")
    assert missing["outcome"] == "refused"
    assert too_many["outcome"] == "refused"
    assert deleted["result"] == {"deleted": 1}
    assert everything["result"] == {"deleted": 2}
    assert empty["result"] == {"count": 0, "bytes": 0, "clips": []}
    assert link["result"]["url"].startswith(
        f"/api/panel_assistant/wake_clips/{entry.entry_id}?authSig="
    )


async def test_a_clip_plays_from_a_signed_link_for_an_administrator_only(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_client: Any,
    hass_client_no_auth: Any,
    panel: Panel,
) -> None:
    await panel.hand_over()
    admin = await hass_ws_client(hass)
    got = await _ui(admin, entry.entry_id, "voice.wake_clips.get", clip=CLIP)

    response = await (await hass_client_no_auth()).get(got["result"]["url"])

    assert response.status == 200
    assert response.content_type == "audio/wav"
    assert await response.read() == _wav()
    path = f"/api/panel_assistant/wake_clips/{entry.entry_id}/{CLIP}"
    reader = await hass_client(hass_read_only_access_token)
    assert (await reader.get(path)).status == 401
    assert (await (await hass_client_no_auth()).get(path)).status == 401


async def test_delete_all_also_removes_audio_an_interrupted_store_left(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    panel: Panel,
) -> None:
    await panel.hand_over()
    folder = _root(hass) / entry.entry_id
    (folder / f"{OTHER}.wav").write_bytes(_wav())
    (folder / f".{'a' * 32}.wav.partial").write_bytes(b"x")
    admin = await hass_ws_client(hass)

    everything = await _ui(admin, entry.entry_id, "voice.wake_clips.delete", all=True)

    assert everything["result"] == {"deleted": 1}
    assert list(folder.iterdir()) == []


async def test_the_download_is_a_zip_for_an_administrator_only(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_client: Any,
    hass_client_no_auth: Any,
    panel: Panel,
) -> None:
    await panel.hand_over()
    admin = await hass_ws_client(hass)
    link = await _ui(admin, entry.entry_id, "voice.wake_clips.download")

    response = await (await hass_client_no_auth()).get(link["result"]["url"])

    assert response.status == 200
    assert response.content_type == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(await response.read()))
    assert sorted(archive.namelist()) == [f"{CLIP}.wav", "metadata.csv"]
    assert archive.read(f"{CLIP}.wav") == _wav()
    table = archive.read("metadata.csv").decode().splitlines()
    assert table[0].startswith("clip,recorded_at,received_at,wake_word")
    assert table[1].startswith(f"{CLIP},2026-12-03T14:05:12.345Z,")

    path = f"/api/panel_assistant/wake_clips/{entry.entry_id}"
    reader = await hass_client(hass_read_only_access_token)
    assert (await reader.get(path)).status == 401
    assert (await (await hass_client_no_auth()).get(path)).status == 401
    assert not list((_root(hass)).glob("tmp*"))
