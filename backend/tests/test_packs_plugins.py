import shutil
from pathlib import Path
from types import MappingProxyType

import pytest
import yaml

from app.core.plugin_loader import (
    INPUT_REGISTRY,
    MAX_YAML_BYTES,
    MAX_YAML_DEPTH,
    PackValidationError,
    freeze_input_registry,
    load_packs,
    load_safe_yaml,
    load_trusted_input_plugins,
    register_input,
    reset_input_registry_for_tests,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILTIN_PACKS_DIR = REPO_ROOT / "packs"


def test_builtin_packs_load_and_hash_deterministically() -> None:
    reg_a = load_packs(BUILTIN_PACKS_DIR)
    reg_b = load_packs(BUILTIN_PACKS_DIR)

    assert set(reg_a.packs.keys()) == {"lang-en", "lang-fr"}
    assert reg_a.disabled_packs == ()
    assert reg_a.packs["lang-fr"].pack_hash == reg_b.packs["lang-fr"].pack_hash
    assert reg_a.packs["lang-en"].pack_hash == reg_b.packs["lang-en"].pack_hash
    assert {
        "fr_clothes_shopping_01",
        "fr_bakery_order_01",
        "en_coffee_order_01",
        "en_casual_smalltalk_01",
    }.issubset(set(reg_a.scenarios.keys()))


@pytest.mark.parametrize(
    "yaml_content",
    [
        "a: 1\na: 2\n",
        "base: &anchor_val\n  x: 1\nref: *anchor_val\n",
        "bad: !custom_tag hello\n",
        "a: 1\n---\nb: 2\n",
        "? [x, y]\n: 1\n",
    ],
)
def test_stage1_safe_yaml_rejects_unsafe_constructs(tmp_path: Path, yaml_content: str) -> None:
    target = tmp_path / "unsafe.yaml"
    target.write_text(yaml_content, encoding="utf-8")
    with pytest.raises(PackValidationError):
        load_safe_yaml(target)


def test_stage1_rejects_oversized_yaml(tmp_path: Path) -> None:
    target = tmp_path / "huge.yaml"
    target.write_bytes(b"a" * (MAX_YAML_BYTES + 1))
    with pytest.raises(PackValidationError, match="文件大小超过"):
        load_safe_yaml(target)


def test_stage1_rejects_symlink_invalid_utf8_and_missing_file(tmp_path: Path) -> None:
    original = tmp_path / "original.yaml"
    original.write_bytes(b"key: \xff\n")
    with pytest.raises(PackValidationError, match="UTF-8"):
        load_safe_yaml(original)

    link = tmp_path / "link.yaml"
    link.symlink_to(original)
    with pytest.raises(PackValidationError, match="符号链接"):
        load_safe_yaml(link)
    with pytest.raises(PackValidationError, match="读取"):
        load_safe_yaml(tmp_path / "missing.yaml")


@pytest.mark.parametrize(("start", "end"), [("[", "]"), ("{key: ", "}")])
def test_stage1_rejects_depth_before_construction(tmp_path: Path, start: str, end: str) -> None:
    target = tmp_path / "nested.yaml"
    nested_content = start * MAX_YAML_DEPTH + "x" + end * MAX_YAML_DEPTH
    target.write_text("root: " + nested_content, encoding="utf-8")
    with pytest.raises(PackValidationError, match="嵌套深度超过"):
        load_safe_yaml(target)

    nested_content = start * (MAX_YAML_DEPTH - 1) + "x" + end * (MAX_YAML_DEPTH - 1)
    target.write_text("root: " + nested_content, encoding="utf-8")
    assert "root" in load_safe_yaml(target)


def test_stage1_checks_nested_mapping_keys_before_construction(tmp_path: Path) -> None:
    target = tmp_path / "nested_key.yaml"
    nested_key = "[" * 1500 + "x" + "]" * 1500
    target.write_text(f"? {nested_key}\n: value", encoding="utf-8")
    with pytest.raises(PackValidationError, match="嵌套深度超过"):
        load_safe_yaml(target)


def test_stage2_and_stage3_validation_and_non_core_isolation(tmp_path: Path) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)

    ext_dir = packs_dir / "lang-broken"
    (ext_dir / "scenarios").mkdir(parents=True)
    (ext_dir / "pack.yaml").write_text(
        """
schema_version: "1.0"
id: "lang-broken"
language_key: "en"
locale: "en-GB"
display_name: "损坏测试包"
unknown_field: true
features:
  allowed_card_types: ["word"]
default_coach_focus: ["collocation"]
""".strip(),
        encoding="utf-8",
    )
    registry = load_packs(packs_dir)
    assert "lang-broken" not in registry.packs
    assert len(registry.disabled_packs) == 1
    assert "unknown_field" in registry.disabled_packs[0].error

    broken_scenario = packs_dir / "lang-en" / "scenarios" / "coffee_order.yaml"
    original = broken_scenario.read_text(encoding="utf-8")
    broken_scenario.write_text(original.replace("max_rounds: 6", "max_rounds: 2"), encoding="utf-8")
    with pytest.raises(PackValidationError) as exc_info:
        load_packs(packs_dir)
    assert exc_info.value.field_path == "max_rounds"


def test_duplicate_scenario_id_points_to_repeated_file(tmp_path: Path) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)
    scenarios = packs_dir / "lang-en" / "scenarios"
    duplicate = scenarios / "z_duplicate.yaml"
    shutil.copyfile(scenarios / "coffee_order.yaml", duplicate)
    with pytest.raises(PackValidationError, match="重复") as error:
        load_packs(packs_dir)
    assert error.value.file_path == str(duplicate)
    assert error.value.field_path == "id"


@pytest.mark.parametrize("malformed_scalar", ['!!int ""', "!!timestamp invalid"])
def test_non_core_pack_with_yaml_scalar_error_is_disabled(
    tmp_path: Path, malformed_scalar: str
) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)
    extension = packs_dir / "lang-broken"
    extension.mkdir()
    manifest_path = extension / "pack.yaml"
    manifest_path.write_text(f"id: {malformed_scalar}\n", encoding="utf-8")

    registry = load_packs(packs_dir)
    assert set(registry.packs) == {"lang-en", "lang-fr"}
    (disabled,) = registry.disabled_packs
    assert disabled.dir_name == extension.name
    assert disabled.error.startswith(f"{manifest_path} [$]: YAML 解析失败")


def test_core_packs_load_before_extensions_and_isolate_invalid_utf8(tmp_path: Path) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)
    core = packs_dir / "lang-en"
    duplicate_pack = packs_dir / "a_claims_core_pack_id"
    shutil.copytree(core, duplicate_pack)
    duplicate_scenario = packs_dir / "b_claims_core_scenario_id"
    shutil.copytree(core, duplicate_scenario)
    manifest_file = duplicate_scenario / "pack.yaml"
    manifest = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
    manifest["id"] = "different-name"
    manifest_file.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    invalid_encoding = packs_dir / "c_invalid_encoding"
    invalid_encoding.mkdir()
    (invalid_encoding / "pack.yaml").write_bytes(b"key: \xff\n")

    registry = load_packs(packs_dir, core_pack_ids=("lang-fr", "lang-en"))
    assert list(registry.packs) == ["lang-en", "lang-fr"]
    assert registry.packs["lang-en"].pack_dir == core
    errors = {pack.dir_name: pack.error for pack in registry.disabled_packs}
    assert "重复的语种包 ID" in errors[duplicate_pack.name]
    duplicate_path = duplicate_scenario / "scenarios" / "casual_smalltalk.yaml"
    assert errors[duplicate_scenario.name].startswith(f"{duplicate_path} [id]: 全局重复的情景 ID")
    assert "UTF-8" in errors[invalid_encoding.name]


def test_pack_hash_uses_only_validated_yaml_files(tmp_path: Path) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)
    lang_en = packs_dir / "lang-en"
    original_hash = load_packs(packs_dir).packs["lang-en"].pack_hash
    (lang_en / "other.yaml").write_bytes(b"\xff" * (MAX_YAML_BYTES + 1))
    (lang_en / "scenarios" / "other.txt").symlink_to(lang_en / "other.yaml")
    assert load_packs(packs_dir).packs["lang-en"].pack_hash == original_hash

    scenario_file = lang_en / "scenarios" / "coffee_order.yaml"
    with scenario_file.open("ab") as scenario:
        scenario.write(b"\n")
    assert load_packs(packs_dir).packs["lang-en"].pack_hash != original_hash


@pytest.mark.parametrize("field", ["term", "sense_key"])
def test_rejects_whitespace_only_vocab_fields(tmp_path: Path, field: str) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)
    scenario_file = packs_dir / "lang-en" / "scenarios" / "coffee_order.yaml"
    scenario = yaml.safe_load(scenario_file.read_text(encoding="utf-8"))
    scenario["fallback_vocab"][0][field] = "\t  \u3000"
    scenario_file.write_text(yaml.safe_dump(scenario), encoding="utf-8")

    with pytest.raises(PackValidationError) as error:
        load_packs(packs_dir)
    assert error.value.field_path == f"fallback_vocab.0.{field}"


@pytest.mark.parametrize("locale", ["en_US", "en-U", "EN-US", "  "])
def test_rejects_invalid_locale(tmp_path: Path, locale: str) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)
    manifest_file = packs_dir / "lang-en" / "pack.yaml"
    manifest = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
    manifest["locale"] = locale
    manifest_file.write_text(yaml.safe_dump(manifest), encoding="utf-8")

    with pytest.raises(PackValidationError) as error:
        load_packs(packs_dir)
    assert error.value.field_path == "locale"


def test_rejects_locale_with_mismatched_language_key(tmp_path: Path) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)
    manifest_file = packs_dir / "lang-fr" / "pack.yaml"
    manifest = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
    manifest["locale"] = "en-US"
    manifest_file.write_text(yaml.safe_dump(manifest), encoding="utf-8")

    with pytest.raises(PackValidationError, match="language_key") as error:
        load_packs(packs_dir)
    assert error.value.file_path == str(manifest_file)
    assert error.value.field_path == "locale"


def test_register_input_load_duplicate_and_freeze() -> None:
    reset_input_registry_for_tests()
    try:
        loaded = load_trusted_input_plugins(("plugins.web_form",))
        from plugins.web_form import WebFormInputPlugin

        assert isinstance(loaded, MappingProxyType)
        assert isinstance(INPUT_REGISTRY, MappingProxyType)
        assert isinstance(loaded["web_form"], WebFormInputPlugin)
        assert isinstance(INPUT_REGISTRY["web_form"], WebFormInputPlugin)
        with pytest.raises(TypeError):
            loaded["another"] = loaded["web_form"]
        with pytest.raises(TypeError):
            INPUT_REGISTRY["another"] = loaded["web_form"]
        with pytest.raises(RuntimeError):
            register_input(WebFormInputPlugin)

        reset_input_registry_for_tests()
        register_input(WebFormInputPlugin)
        with pytest.raises(ValueError, match="Duplicate plugin_id: web_form"):
            register_input(WebFormInputPlugin)
        frozen = freeze_input_registry()
        assert isinstance(frozen, MappingProxyType)
        with pytest.raises(RuntimeError):
            register_input(WebFormInputPlugin)
        with pytest.raises(ValueError, match="Duplicate plugin_id: web_form"):
            load_trusted_input_plugins(("plugins.web_form", "plugins.web_form"))
        reloaded = load_trusted_input_plugins(("plugins.web_form",))
        assert reloaded["web_form"] is not loaded["web_form"]
    finally:
        reset_input_registry_for_tests()
