from pathlib import Path
import shutil
import pytest
from app.core.plugin_loader import (
    INPUT_REGISTRY,
    FetchPage,
    PackValidationError,
    PluginContext,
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
    ],
)
def test_stage1_safe_yaml_rejects_unsafe_constructs(tmp_path: Path, yaml_content: str) -> None:
    target = tmp_path / "unsafe.yaml"
    target.write_text(yaml_content, encoding="utf-8")
    with pytest.raises(PackValidationError):
        load_safe_yaml(target)


def test_stage1_rejects_oversized_yaml(tmp_path: Path) -> None:
    target = tmp_path / "huge.yaml"
    target.write_text("k: '" + ("a" * (130 * 1024)) + "'\n", encoding="utf-8")
    with pytest.raises(PackValidationError):
        load_safe_yaml(target)


def test_stage2_and_stage3_validation_and_non_core_isolation(tmp_path: Path) -> None:
    packs_dir = tmp_path / "packs"
    shutil.copytree(BUILTIN_PACKS_DIR, packs_dir)

    # 非核心损坏扩展包应被禁用而不拖垮核心包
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

    # 核心包阶段轮次之和超过 max_rounds 必须快速失败
    broken_scenario = packs_dir / "lang-en" / "scenarios" / "coffee_order.yaml"
    original = broken_scenario.read_text(encoding="utf-8")
    broken_scenario.write_text(original.replace("max_rounds: 6", "max_rounds: 2"), encoding="utf-8")
    with pytest.raises(PackValidationError) as exc_info:
        load_packs(packs_dir)
    assert exc_info.value.field_path == "max_rounds"


def test_register_input_load_duplicate_and_freeze() -> None:
    try:
        reset_input_registry_for_tests()
        loaded = load_trusted_input_plugins(("plugins.web_form",))
        assert "web_form" in loaded
        assert "web_form" in INPUT_REGISTRY

        with pytest.raises(RuntimeError):
            @register_input
            class LatePlugin:
                protocol_version = "1.0"
                plugin_id = "late_plugin"
                source_type = "rss"

                async def fetch(
                    self,
                    ctx: PluginContext,
                    cursor: str | None,
                    limit: int = 20,
                ) -> FetchPage:
                    return FetchPage(items=[], next_cursor=None)

        reset_input_registry_for_tests()

        @register_input
        class FirstPlugin:
            protocol_version = "1.0"
            plugin_id = "dup_id"
            source_type = "rss"

            async def fetch(
                self,
                ctx: PluginContext,
                cursor: str | None,
                limit: int = 20,
            ) -> FetchPage:
                return FetchPage(items=[], next_cursor=None)

        with pytest.raises(ValueError):
            @register_input
            class SecondPlugin:
                protocol_version = "1.0"
                plugin_id = "dup_id"
                source_type = "rss"

                async def fetch(
                    self,
                    ctx: PluginContext,
                    cursor: str | None,
                    limit: int = 20,
                ) -> FetchPage:
                    return FetchPage(items=[], next_cursor=None)

        freeze_input_registry()
    finally:
        reset_input_registry_for_tests()
        load_trusted_input_plugins(("plugins.web_form",))
