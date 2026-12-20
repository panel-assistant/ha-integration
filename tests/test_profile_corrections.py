"""Verify Panel Assistant's supplied profiles carry the hardware corrections."""

import hashlib
from pathlib import Path

import yaml

PROFILES = (
    Path(__file__).parents[1] / "custom_components/panel_assistant/device_profiles"
)


def _load(name: str) -> dict:
    return yaml.safe_load((PROFILES / name).read_text(encoding="utf-8"))


def test_portal_gen1_aloha_and_ohana_profiles_discriminate_by_hardware() -> None:
    aloha = _load("meta-portal-plus-gen1.yaml")
    ohana = _load("meta-portal-10-gen1.yaml")

    aloha_preds = {p["field"]: p["values"] for p in aloha["match"]["any"][0]["all"]}
    ohana_preds = {p["field"]: p["values"] for p in ohana["match"]["any"][0]["all"]}
    assert aloha_preds == {"device": ["aloha"], "hardware": ["aloha"]}
    assert ohana_preds["hardware"] == ["ohana"]
    assert "aloha" in ohana_preds["device"]

    assert aloha["display"]["geometry"][0]["width_px"] == 1920
    assert aloha["display"]["geometry"][0]["height_px"] == 1080
    assert ohana["display"]["geometry"][0]["width_px"] == 1280
    assert ohana["display"]["geometry"][0]["height_px"] == 800
    assert aloha["sensors"]["proximity"] is False
    assert ohana["sensors"]["proximity"] is False


def test_p76s01_light_only_and_humansensor_vendor_default() -> None:
    doc = _load("sunworld-p76s01.yaml")
    assert "proximity_technology" not in doc["sensors"]
    assert doc["sensors"]["light_technology"] == "Ambient light"
    assert doc["sensors"]["ex_ctl_human"] is True
    pkgs = {p["package"]: p for p in doc["provisioning"]["packages"]}
    hs = pkgs["com.portworld.humansensor"]
    assert hs["desired_state"] == "disabled"
    assert hs["importance"] == "recommended"
    assert "persist.sys.humansensor.switch=false" in hs["note"]


def test_tpa10_vendor_software_defaults_and_restore_listed_launcher() -> None:
    doc = _load("tpa10.yaml")
    pkgs = {p["package"]: p for p in doc["provisioning"]["packages"]}
    for name in (
        "com.smartos.xinch.hardware",
        "com.smartos.xinch.provision",
        "com.smartos.xinch.communicate",
        "com.smartos.xinch.smartiot",
        "com.smartos.xinch.smarthome",
        "com.smartos.xinch.monitor",
        "com.tuya.devicetest",
        "com.smartos.xinch.setting",
    ):
        assert pkgs[name]["desired_state"] == "disabled"
        assert pkgs[name]["importance"] == "recommended"
    assert "radio" in pkgs["com.smartos.xinch.hardware"]["note"].lower()
    assert "Alexa" in pkgs["com.smartos.xinch.hardware"]["note"]
    assert "OTA" in pkgs["com.smartos.xinch.hardware"]["note"]
    assert pkgs["com.smartos.xinch.launcher"]["importance"] == "optional"
    assert "launcher" in pkgs["com.smartos.xinch.launcher"]["tags"]


def test_nspanel_pro_gen2_relay_and_proximity_polarity() -> None:
    doc = _load("nspanel-pro-gen2.yaml")
    assert doc["hardware"]["relay_base"] == "/sys/class/st_relay"
    assert doc["hardware"]["relay_count"] == 2
    assert doc["hardware"]["relay_polarity"] == "normal"
    cal = doc["sensors"]["proximity_calibration"]
    assert cal["mode"] == "binary"
    assert cal["clear_raw"] == 0.0
    assert cal["near_raw"] == 1.0


def test_smt1019_vi530x_abs_hat1x_comment() -> None:
    raw = (PROFILES / "smt1019.yaml").read_text(encoding="utf-8")
    assert "ABS_HAT1X 0x0012" in raw
    assert "ABS_DISTANCE 0x0012" not in raw


async def test_profile_library_loads_named_corrected_profile_set(hass) -> None:
    """Prove the named supplied profile set loads through ProfileLibrary."""
    from custom_components.panel_assistant.device_profiles import (
        async_get_profile_library,
        async_setup_device_profiles,
    )

    await async_setup_device_profiles(hass)
    library = await async_get_profile_library(hass)
    by_id = {p["ref"]["id"]: p for p in library.view()["profiles"]}
    expected_min_core = {
        "meta-portal": "1.1.0-rc1",
        "meta-portal-plus-gen1": "1.1.0-rc1",
        "meta-portal-10-gen1": "1.1.0-rc1",
        "sunworld-p76s01": "1.1.0-rc1",
        "tpa10": "1.1.0-rc1",
        # Gen 2 1.0.6 dropped ezsp_mode; binary proximity calibration stays gated by
        # follow_target_supported below.
        "nspanel-pro-gen2": "1.0.0",
        "smt1019": "1.1.0-rc1",
    }
    assert set(expected_min_core) <= set(by_id)
    for pid, min_core in expected_min_core.items():
        path = PROFILES / f"{pid}.yaml"
        assert path.is_file()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert by_id[pid]["ref"]["revision"] == digest
        doc = _load(f"{pid}.yaml")
        assert doc["requires"]["min_core_version"] == min_core


def test_gen2_binary_calibration_blocked_on_unfixed_rc1_receiver() -> None:
    """Managed delivery must not push Gen 2 1.0.5 onto an unfixed 1.1.0-rc1 core."""
    from custom_components.panel_assistant.profile_convergence import (
        follow_target_supported,
    )

    gen2_path = PROFILES / "nspanel-pro-gen2.yaml"
    gen2_yaml = gen2_path.read_text(encoding="utf-8")
    gen2_ref = {
        "id": "nspanel-pro-gen2",
        "revision": hashlib.sha256(gen2_path.read_bytes()).hexdigest(),
    }
    older_ref = {"id": "nspanel-pro-gen2", "revision": "0" * 64}

    unfixed_catalog = {
        "profiles": [
            {"ref": older_ref, "origin": "bundled", "compatible": True},
        ]
    }
    for source in ("supplied", "panel", "type"):
        for version, code in (
            ("1.1.0-rc1", 3172),
            ("1.1.0", 1),
            ("dev-build", 1),
            (None, None),
        ):
            assert (
                follow_target_supported(
                    unfixed_catalog,
                    gen2_ref,
                    source,
                    intent_yaml=gen2_yaml,
                    app_version=version,
                    app_version_code=code,
                )
                is False
            )

    fixed_rc1_catalog = {
        "profiles": [
            {"ref": gen2_ref, "origin": "bundled", "compatible": True},
        ]
    }
    assert (
        follow_target_supported(
            fixed_rc1_catalog,
            gen2_ref,
            "supplied",
            intent_yaml=gen2_yaml,
            app_version="1.1.0",
            app_version_code=1,
        )
        is True
    )
    assert (
        follow_target_supported(
            fixed_rc1_catalog,
            gen2_ref,
            "supplied",
            intent_yaml=gen2_yaml,
            app_version="1.1.0-rc1",
            app_version_code=3179,
        )
        is True
    )
    assert (
        follow_target_supported(
            unfixed_catalog,
            gen2_ref,
            "supplied",
            intent_yaml=gen2_yaml,
            app_version="1.1.0-rc2",
            app_version_code=3181,
        )
        is True
    )
