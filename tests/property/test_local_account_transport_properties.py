"""Property tests for ``panel_assistant.local_account_transport``.

Covers the sealed offer sent to a panel, the exact binding rules that decide
whether a panel's grant is accepted, and the binding and release updates to the
config entry data, using plain fake Home Assistant objects.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_NORMAL
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import local_account_transport as lat
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
)
from custom_components.panel_assistant.local_account import (
    DATA_LOCAL_ACCOUNTS,
    LocalAccountBinding,
)

ids = st.text("abcdef0123456789", min_size=1, max_size=6)
texts = st.text(min_size=1, max_size=40)
session_tokens = st.text(st.characters(codec="ascii"), min_size=1, max_size=40)


class FakeAccounts:
    _loaded = True

    def __init__(self, binding, managed_user=None):
        self._binding = binding
        self._managed_user = managed_user

    def binding(self, entry_id):
        return self._binding

    def manages_user(self, user_id):
        return user_id == self._managed_user


class FakeEntries:
    def async_update_entry(self, entry, *, data):
        entry.data = data


class FakeAuth:
    def __init__(self, tokens):
        self.tokens = tokens

    def async_get_refresh_token(self, refresh_id):
        return self.tokens.get(refresh_id)


def make_hass(accounts=None, tokens=None):
    return SimpleNamespace(
        data={DATA_LOCAL_ACCOUNTS: accounts} if accounts is not None else {},
        auth=FakeAuth(tokens or {}),
        config_entries=FakeEntries(),
    )


def managed_token(user_id, **overrides):
    group = SimpleNamespace(id=GROUP_ID_USER)
    user = SimpleNamespace(
        id=user_id,
        is_active=True,
        local_only=True,
        system_generated=False,
        is_admin=False,
        is_owner=False,
        groups=[group],
    )
    return SimpleNamespace(token_type=TOKEN_TYPE_NORMAL, user=user)


bindings = st.builds(
    LocalAccountBinding,
    previous_user_id=ids,
    previous_refresh_id=ids,
    user_id=ids,
    refresh_id=ids,
    active=st.booleans(),
)
entry_data = st.fixed_dictionaries(
    {},
    optional={
        CONF_TRANSPORT_USER_ID: ids,
        CONF_LOCAL_ACCOUNT_SETUP_DID: ids,
        CONF_LOCAL_ACCOUNT_REFRESH_ID: ids,
        CONF_REST_API_FALLBACK: st.booleans(),
        "other": ids,
    },
)


@given(
    session_token=session_tokens,
    previous_refresh=texts,
    other_refresh=texts,
    user_id=ids,
    client_id=texts,
    token=texts,
)
def test_seal_round_trips_only_with_the_previous_refresh_token(
    session_token, previous_refresh, other_refresh, user_id, client_id, token
):
    """The offer decrypts to the candidate only under the previous refresh token.

    Promised by ``_seal`` in ``local_account_transport``: the key derives from the
    previous refresh token, with session token and offer id bound as context.
    """
    candidate = SimpleNamespace(
        user=SimpleNamespace(id=user_id), client_id=client_id, token=token
    )
    sealed = lat._seal(session_token, previous_refresh, candidate)
    context = (
        f"panel-assistant/local-account/v1:{session_token}:{sealed['offer_id']}"
    ).encode("ascii")

    def open_with(secret, ctx=context):
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=ctx).derive(
            secret.encode()
        )
        return AESGCM(key).decrypt(
            bytes.fromhex(sealed["nonce"]), bytes.fromhex(sealed["ciphertext"]), ctx
        )

    assert json.loads(open_with(previous_refresh)) == {
        "user_id": user_id,
        "client_id": client_id,
        "refresh_token": token,
    }
    if other_refresh != previous_refresh:
        try:
            open_with(other_refresh)
        except InvalidTag:
            pass
        else:
            raise AssertionError("sealed offer opened with the wrong secret")


@given(
    session_token=session_tokens,
    previous_refresh=texts,
    token=texts,
)
def test_seal_is_fresh_for_every_offer(session_token, previous_refresh, token):
    """Two seals of the same candidate never share an offer id or nonce.

    Promised by ``_seal``: each offer draws a new offer id and nonce.
    """
    candidate = SimpleNamespace(
        user=SimpleNamespace(id="u"), client_id="c", token=token
    )
    first = lat._seal(session_token, previous_refresh, candidate)
    second = lat._seal(session_token, previous_refresh, candidate)
    assert first["offer_id"] != second["offer_id"]
    assert first["nonce"] != second["nonce"]


@given(
    data=entry_data,
    binding=bindings,
    user_id=ids,
    refresh_id=ids,
    use_user=st.booleans(),
    use_refresh=st.booleans(),
    set_refresh=st.booleans(),
    force=st.tuples(st.booleans(), st.booleans(), st.booleans()),
)
@settings(max_examples=200)
def test_bind_applies_only_an_exact_active_binding(
    data, binding, user_id, refresh_id, use_user, use_refresh, set_refresh, force
):
    """Binding refuses unless the active binding matches, and then rewrites data.

    Promised by ``async_bind_local_account``: it applies the active binding for
    the exact user and refresh id; a refusal leaves entry data untouched.
    """
    user_id = binding.user_id if use_user else user_id
    refresh_id = binding.refresh_id if use_refresh else refresh_id
    if force[0]:
        data = {**data, CONF_LOCAL_ACCOUNT_SETUP_DID: "did"}
    if force[1]:
        data = {**data, CONF_REST_API_FALLBACK: True}
    if force[2]:
        data = {**data, CONF_TRANSPORT_USER_ID: binding.user_id}
    if set_refresh:
        data = {**data, CONF_LOCAL_ACCOUNT_REFRESH_ID: binding.refresh_id}
    entry = SimpleNamespace(entry_id="e", data=dict(data))
    hass = make_hass(FakeAccounts(binding))
    attached = (
        data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) is not None
        or data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID) == binding.refresh_id
    )
    result = lat.async_bind_local_account(hass, entry, user_id, refresh_id)
    exact = (
        attached
        and binding.active
        and binding.refresh_id == refresh_id
        and binding.user_id == user_id
    )
    assert result is exact
    if not result:
        assert entry.data == data
        return
    assert entry.data[CONF_TRANSPORT_USER_ID] == binding.user_id
    assert entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID] == binding.refresh_id
    assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data
    if data.get(CONF_TRANSPORT_USER_ID) != binding.user_id:
        assert CONF_REST_API_FALLBACK not in entry.data
    else:
        assert entry.data.get(CONF_REST_API_FALLBACK) == data.get(
            CONF_REST_API_FALLBACK
        )
    assert entry.data.get("other") == data.get("other")


@given(data=entry_data, binding=bindings)
def test_bind_is_idempotent_and_recognised_as_managed(data, binding):
    """A second bind changes nothing, and the bound grant then authenticates.

    Promised by ``async_bind_local_account`` ("apply the active binding") and
    ``is_active_managed_grant`` ("recognize the enrolled grant").
    """
    binding = LocalAccountBinding(
        binding.previous_user_id,
        binding.previous_refresh_id,
        binding.user_id,
        binding.refresh_id,
        True,
    )
    uid, rid = binding.user_id, binding.refresh_id
    data = {**data, CONF_LOCAL_ACCOUNT_SETUP_DID: "did"}
    entry = SimpleNamespace(entry_id="e", data=data)
    hass = make_hass(
        FakeAccounts(binding), {binding.refresh_id: managed_token(binding.user_id)}
    )
    assert lat.async_bind_local_account(
        hass, entry, binding.user_id, binding.refresh_id
    )
    after = dict(entry.data)
    assert lat.async_bind_local_account(
        hass, entry, binding.user_id, binding.refresh_id
    )
    assert entry.data == after
    assert lat.is_active_managed_grant(hass, entry, uid, rid)
    assert lat.panel_auth_matches(hass, entry, uid, rid)


@given(data=entry_data)
def test_release_removes_only_the_local_account_keys(data):
    """Release drops the setup and refresh keys, keeps the rest, and is idempotent.

    Promised by ``async_release_local_account`` ("detach a managed grant").
    """
    entry = SimpleNamespace(entry_id="e", data=dict(data))
    hass = make_hass()
    lat.async_release_local_account(hass, entry)
    expected = {
        k: v
        for k, v in data.items()
        if k not in (CONF_LOCAL_ACCOUNT_SETUP_DID, CONF_LOCAL_ACCOUNT_REFRESH_ID)
    }
    assert entry.data == expected
    lat.async_release_local_account(hass, entry)
    assert entry.data == expected


@given(
    user_id=ids,
    refresh_id=ids,
    flag=st.sampled_from(
        ["inactive", "remote", "system", "admin", "owner", "group", "type", "user"]
    ),
)
def test_managed_grant_requires_every_condition(user_id, refresh_id, flag):
    """A grant counts as managed only for an ordinary local-only user account.

    Promised by ``_managed_grant`` in ``local_account_transport``.
    """
    token = managed_token(user_id)
    hass = make_hass(tokens={refresh_id: token})
    assert lat._managed_grant(hass, user_id, refresh_id)
    user = token.user
    if flag == "inactive":
        user.is_active = False
    elif flag == "remote":
        user.local_only = False
    elif flag == "system":
        user.system_generated = True
    elif flag == "admin":
        user.is_admin = True
    elif flag == "owner":
        user.is_owner = True
    elif flag == "group":
        user.groups = [SimpleNamespace(id="system-admin")]
    elif flag == "type":
        token.token_type = "long_lived_access_token"
    else:
        user.id = user_id + "x"
    assert not lat._managed_grant(hass, user_id, refresh_id)
    assert not lat._managed_grant(hass, user_id, None)
    assert not lat._managed_grant(hass, user_id, refresh_id + "-missing")
