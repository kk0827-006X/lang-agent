import hashlib
import importlib
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
import yaml
from pydantic import ValidationError
from app.core.pack_schemas import CEFR_ORDER, PackManifest, ScenarioManifest

logger = logging.getLogger(__name__)

MAX_YAML_BYTES = 128 * 1024
MAX_YAML_DEPTH = 16


class PackValidationError(ValueError):
    def __init__(self, file_path: Path | str, field_path: str, detail: str) -> None:
        self.file_path = str(file_path)
        self.field_path = field_path
        self.detail = detail
        super().__init__(f"{self.file_path} [{self.field_path}]: {self.detail}")


class _StrictSafeLoader(yaml.SafeLoader):
    pass


def _reject_custom_tag(loader: yaml.Loader, tag_suffix: str, node: yaml.Node) -> None:
    raise yaml.constructor.ConstructorError(
        "while constructing a node",
        node.start_mark,
        f"forbidden YAML tag {node.tag!r}",
        node.start_mark,
    )


def _construct_mapping_no_duplicates(
    loader: _StrictSafeLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping_no_duplicates,
)
_StrictSafeLoader.add_multi_constructor("", _reject_custom_tag)


def _check_depth(value: Any, file_path: Path, current_depth: int = 1) -> None:
    if current_depth > MAX_YAML_DEPTH:
        raise PackValidationError(file_path, "$", f"YAML 嵌套深度超过上限 {MAX_YAML_DEPTH}")
    if isinstance(value, dict):
        for child in value.values():
            _check_depth(child, file_path, current_depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_depth(item, file_path, current_depth + 1)


# [导读] 第一关安全 YAML 加载器：限制体积与嵌套深度，禁用锚点、别名、重复键和自定义标签
def load_safe_yaml(file_path: Path) -> dict[str, Any]:
    raw_bytes = file_path.read_bytes()
    if len(raw_bytes) > MAX_YAML_BYTES:
        raise PackValidationError(
            file_path,
            "$",
            f"YAML 文件大小超过 {MAX_YAML_BYTES} 字节限制",
        )
    text = raw_bytes.decode("utf-8")

    try:
        for event in yaml.parse(text, Loader=_StrictSafeLoader):
            if isinstance(event, yaml.AliasEvent):
                raise PackValidationError(file_path, "$", "禁止使用 YAML 别名（Alias）")
            if getattr(event, "anchor", None) is not None:
                raise PackValidationError(file_path, "$", "禁止使用 YAML 锚点（Anchor）")

        docs = list(yaml.load_all(text, Loader=_StrictSafeLoader))
    except PackValidationError:
        raise
    except yaml.YAMLError as exc:
        raise PackValidationError(file_path, "$", f"YAML 解析失败: {exc}") from exc

    if len(docs) != 1 or not isinstance(docs[0], dict):
        raise PackValidationError(file_path, "$", "YAML 必须为单个映射对象（single-document mapping）")

    _check_depth(docs[0], file_path)
    return docs[0]


def _format_pydantic_error(file_path: Path, exc: ValidationError) -> PackValidationError:
    first = exc.errors()[0]
    loc = ".".join(str(part) for part in first["loc"]) or "$"
    return PackValidationError(file_path, loc, first["msg"])


# [导读] 第三关语义校验：确保剧本阶段、轮次预算与兜底词汇在逻辑上自洽
def _validate_scenario_semantics(
    scenario: ScenarioManifest,
    pack: PackManifest,
    file_path: Path,
) -> None:
    if scenario.language_key != pack.language_key:
        raise PackValidationError(
            file_path,
            "language_key",
            f"情景语种 {scenario.language_key!r} 与语种包 {pack.language_key!r} 不一致",
        )
    if CEFR_ORDER[scenario.cefr_range[0]] > CEFR_ORDER[scenario.cefr_range[1]]:
        raise PackValidationError(
            file_path,
            "cefr_range",
            f"CEFR 下限 {scenario.cefr_range[0]} 不能高于上限 {scenario.cefr_range[1]}",
        )

    seen_stages: set[str] = set()
    min_turns_sum = 0
    for idx, stage in enumerate(scenario.stages):
        if stage.id in seen_stages:
            raise PackValidationError(file_path, f"stages.{idx}.id", f"重复阶段 ID: {stage.id}")
        seen_stages.add(stage.id)
        if stage.max_stage_turns < stage.exit_criteria.min_stage_turns:
            raise PackValidationError(
                file_path,
                f"stages.{idx}.max_stage_turns",
                "max_stage_turns 不能小于 exit_criteria.min_stage_turns",
            )
        min_turns_sum += stage.exit_criteria.min_stage_turns

    if min_turns_sum > scenario.max_rounds:
        raise PackValidationError(
            file_path,
            "max_rounds",
            f"各阶段最小轮次总和 ({min_turns_sum}) 超过全局 max_rounds ({scenario.max_rounds})",
        )

    seen_vocab: set[tuple[str, str, str]] = set()
    for idx, item in enumerate(scenario.fallback_vocab):
        if item.card_type not in pack.features.allowed_card_types:
            raise PackValidationError(
                file_path,
                f"fallback_vocab.{idx}.card_type",
                f"词卡类型 {item.card_type!r} 未在语种包 allowed_card_types 中启用",
            )
        key = (item.term.strip(), item.sense_key.strip(), item.card_type)
        if key in seen_vocab:
            raise PackValidationError(
                file_path,
                f"fallback_vocab.{idx}",
                f"重复的兜底词汇键: {key}",
            )
        seen_vocab.add(key)


def _compute_pack_hash(pack_dir: Path) -> str:
    digest = hashlib.sha256()
    for file_path in sorted(p for p in pack_dir.rglob("*") if p.is_file()):
        rel = file_path.relative_to(pack_dir).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file_path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class LoadedPack:
    manifest: PackManifest
    scenarios: tuple[ScenarioManifest, ...]
    pack_hash: str
    pack_dir: Path


@dataclass(frozen=True, slots=True)
class DisabledPack:
    dir_name: str
    error: str


@dataclass(frozen=True, slots=True)
class PackRegistry:
    packs: dict[str, LoadedPack]
    scenarios: dict[str, ScenarioManifest]
    disabled_packs: tuple[DisabledPack, ...]


def _load_single_pack(pack_dir: Path) -> LoadedPack:
    manifest_path = pack_dir / "pack.yaml"
    if not manifest_path.is_file():
        raise PackValidationError(manifest_path, "$", "缺少 pack.yaml")

    raw_manifest = load_safe_yaml(manifest_path)
    try:
        manifest = PackManifest.model_validate(raw_manifest)
    except ValidationError as exc:
        raise _format_pydantic_error(manifest_path, exc) from exc

    scenarios_dir = pack_dir / "scenarios"
    loaded_scenarios: list[ScenarioManifest] = []
    if scenarios_dir.is_dir():
        for scenario_path in sorted(scenarios_dir.glob("*.yaml")):
            raw_scenario = load_safe_yaml(scenario_path)
            try:
                scenario = ScenarioManifest.model_validate(raw_scenario)
            except ValidationError as exc:
                raise _format_pydantic_error(scenario_path, exc) from exc
            _validate_scenario_semantics(scenario, manifest, scenario_path)
            loaded_scenarios.append(scenario)

    return LoadedPack(
        manifest=manifest,
        scenarios=tuple(loaded_scenarios),
        pack_hash=_compute_pack_hash(pack_dir),
        pack_dir=pack_dir,
    )


# [导读] 语种包总装载入口：串联三关校验，核心包异常立即失败，扩展包异常隔离禁用
def load_packs(
    packs_dir: Path,
    core_pack_ids: tuple[str, ...] = ("lang-en", "lang-fr"),
) -> PackRegistry:
    if not packs_dir.is_dir():
        raise PackValidationError(packs_dir, "$", "packs 目录不存在")

    packs: dict[str, LoadedPack] = {}
    scenarios: dict[str, ScenarioManifest] = {}
    disabled: list[DisabledPack] = []

    for candidate_dir in sorted(p for p in packs_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        is_core = candidate_dir.name in core_pack_ids
        try:
            loaded = _load_single_pack(candidate_dir)
            if loaded.manifest.id in packs:
                raise PackValidationError(
                    candidate_dir / "pack.yaml",
                    "id",
                    f"重复的语种包 ID: {loaded.manifest.id}",
                )
            for scenario in loaded.scenarios:
                if scenario.id in scenarios:
                    raise PackValidationError(
                        candidate_dir / "scenarios",
                        "id",
                        f"全局重复的情景 ID: {scenario.id}",
                    )
            packs[loaded.manifest.id] = loaded
            for scenario in loaded.scenarios:
                scenarios[scenario.id] = scenario
        except PackValidationError as exc:
            if is_core:
                raise
            logger.warning("非核心语种包 %s 校验失败，已禁用: %s", candidate_dir.name, exc)
            disabled.append(DisabledPack(dir_name=candidate_dir.name, error=str(exc)))

    for core_id in core_pack_ids:
        if core_id not in packs:
            raise PackValidationError(packs_dir / core_id, "$", f"缺少核心语种包: {core_id}")

    return PackRegistry(
        packs=packs,
        scenarios=scenarios,
        disabled_packs=tuple(disabled),
    )


@dataclass(frozen=True, slots=True)
class RawInputItem:
    external_key: str
    feed_id: str
    language_key: str
    title: str
    raw_text: str
    media_bytes: bytes | None = None
    media_mime: str | None = None
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class FetchPage:
    items: list[RawInputItem]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class PluginContext:
    profile_id: str
    language_key: str
    cefr_level: str
    plugin_config: dict[str, Any]


# [导读] 外部数据源插件统一协议，所有输入插件（表单、早报、视频）都实现这一接口
@runtime_checkable
class InputPlugin(Protocol):
    protocol_version: str
    plugin_id: str
    source_type: str

    async def fetch(
        self,
        ctx: PluginContext,
        cursor: str | None,
        limit: int = 20,
    ) -> FetchPage:
        ...


INPUT_REGISTRY: dict[str, InputPlugin] = {}
_INPUT_REGISTRY_FROZEN = False


def register_input(cls: type[InputPlugin]) -> type[InputPlugin]:
    if _INPUT_REGISTRY_FROZEN:
        raise RuntimeError("INPUT_REGISTRY 已冻结，禁止运行期新增插件")
    instance = cls()
    if not isinstance(instance, InputPlugin):
        raise TypeError(f"{cls.__name__} 未实现 InputPlugin 协议")
    if instance.protocol_version != "1.0":
        raise ValueError(f"不支持的插件协议版本: {instance.protocol_version}")
    if instance.plugin_id in INPUT_REGISTRY:
        raise ValueError(f"Duplicate plugin_id: {instance.plugin_id}")
    INPUT_REGISTRY[instance.plugin_id] = instance
    return cls


def freeze_input_registry() -> None:
    global _INPUT_REGISTRY_FROZEN
    _INPUT_REGISTRY_FROZEN = True


def is_input_registry_frozen() -> bool:
    return _INPUT_REGISTRY_FROZEN


def reset_input_registry_for_tests() -> None:
    global _INPUT_REGISTRY_FROZEN
    INPUT_REGISTRY.clear()
    _INPUT_REGISTRY_FROZEN = False


# [约束] 启动阶段导入受信内置插件后立即冻结注册表，禁止运行期动态挂载未知插件
def load_trusted_input_plugins(module_paths: tuple[str, ...]) -> dict[str, InputPlugin]:
    if _INPUT_REGISTRY_FROZEN:
        return dict(INPUT_REGISTRY)
    INPUT_REGISTRY.clear()
    for module_path in module_paths:
        if module_path in sys.modules:
            importlib.reload(sys.modules[module_path])
        else:
            importlib.import_module(module_path)
    freeze_input_registry()
    return dict(INPUT_REGISTRY)
