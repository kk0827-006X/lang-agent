import hashlib
import importlib
import logging
import os
import stat
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from types import MappingProxyType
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
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                "found an unhashable key",
                key_node.start_mark,
            ) from exc
        if duplicate:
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


# [导读] 第一关安全 YAML 加载器：限制体积与嵌套深度，禁用锚点、别名、重复键和自定义标签
def load_safe_yaml(file_path: Path) -> dict[str, Any]:
    data, _ = _load_safe_yaml_with_bytes(file_path)
    return data


def _load_safe_yaml_with_bytes(file_path: Path) -> tuple[dict[str, Any], bytes]:
    try:
        if file_path.is_symlink():
            raise PackValidationError(file_path, "$", "禁止读取 YAML 符号链接")
        # [约束] 打开时禁止跟随符号链接，且只能从普通文件读取固定上限的字节。
        with os.fdopen(os.open(file_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise PackValidationError(file_path, "$", "YAML 必须为普通文件")
            raw_bytes = stream.read(MAX_YAML_BYTES + 1)
    except OSError as exc:
        raise PackValidationError(file_path, "$", f"读取 YAML 失败: {exc}") from exc

    if len(raw_bytes) > MAX_YAML_BYTES:
        raise PackValidationError(
            file_path,
            "$",
            f"YAML 文件大小超过 {MAX_YAML_BYTES} 字节限制",
        )
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PackValidationError(file_path, "$", f"YAML 必须使用 UTF-8 编码: {exc}") from exc

    try:
        depth = 0
        for event in yaml.parse(text, Loader=_StrictSafeLoader):
            if isinstance(event, yaml.AliasEvent):
                raise PackValidationError(file_path, "$", "禁止使用 YAML 别名（Alias）")
            if getattr(event, "anchor", None) is not None:
                raise PackValidationError(file_path, "$", "禁止使用 YAML 锚点（Anchor）")
            if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                depth += 1
                if depth > MAX_YAML_DEPTH:
                    raise PackValidationError(
                        file_path, "$", f"YAML 嵌套深度超过上限 {MAX_YAML_DEPTH}"
                    )
            elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                depth -= 1

        data = yaml.load(text, Loader=_StrictSafeLoader)
    except PackValidationError:
        raise
    except (
        yaml.YAMLError,
        UnicodeDecodeError,
        OSError,
        IndexError,
        AttributeError,
        ValueError,
        KeyError,
        OverflowError,
    ) as exc:
        raise PackValidationError(file_path, "$", f"YAML 解析失败: {exc}") from exc

    if not isinstance(data, dict):
        raise PackValidationError(file_path, "$", "YAML 必须为单个映射对象（single-document mapping）")

    return data, raw_bytes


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


def _compute_pack_hash(validated_files: Iterable[tuple[str, bytes]]) -> str:
    digest = hashlib.sha256()
    for rel, raw_bytes in sorted(validated_files):
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(raw_bytes)
        digest.update(b"\0")
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class LoadedPack:
    manifest: PackManifest
    scenarios: tuple[ScenarioManifest, ...]
    scenario_paths: MappingProxyType[str, Path]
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
    if pack_dir.is_symlink():
        raise PackValidationError(pack_dir, "$", "禁止使用语种包目录符号链接")
    manifest_path = pack_dir / "pack.yaml"
    raw_manifest, manifest_bytes = _load_safe_yaml_with_bytes(manifest_path)
    try:
        manifest = PackManifest.model_validate(raw_manifest)
    except ValidationError as exc:
        raise _format_pydantic_error(manifest_path, exc) from exc

    scenarios_dir = pack_dir / "scenarios"
    if scenarios_dir.is_symlink():
        raise PackValidationError(scenarios_dir, "$", "禁止使用剧本目录符号链接")
    loaded_scenarios: list[ScenarioManifest] = []
    scenario_paths: dict[str, Path] = {}
    validated_files = [(manifest_path.name, manifest_bytes)]
    if scenarios_dir.is_dir():
        try:
            candidate_paths = sorted(path for path in scenarios_dir.iterdir() if path.suffix == ".yaml")
        except OSError as exc:
            raise PackValidationError(scenarios_dir, "$", f"读取剧本目录失败: {exc}") from exc
        for scenario_path in candidate_paths:
            raw_scenario, scenario_bytes = _load_safe_yaml_with_bytes(scenario_path)
            try:
                scenario = ScenarioManifest.model_validate(raw_scenario)
            except ValidationError as exc:
                raise _format_pydantic_error(scenario_path, exc) from exc
            if scenario.id in scenario_paths:
                raise PackValidationError(scenario_path, "id", f"包内重复的情景 ID: {scenario.id}")
            _validate_scenario_semantics(scenario, manifest, scenario_path)
            scenario_paths[scenario.id] = scenario_path
            loaded_scenarios.append(scenario)
            validated_files.append((scenario_path.relative_to(pack_dir).as_posix(), scenario_bytes))

    return LoadedPack(
        manifest=manifest,
        scenarios=tuple(loaded_scenarios),
        scenario_paths=MappingProxyType(scenario_paths),
        pack_hash=_compute_pack_hash(validated_files),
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

    core_ids = set(core_pack_ids)
    core_dirs = [packs_dir / core_id for core_id in sorted(core_ids)]
    extension_dirs = sorted(
        path for path in packs_dir.iterdir()
        if path.name not in core_ids and not path.name.startswith(".") and path.is_dir()
    )
    for candidate_dir in core_dirs + extension_dirs:
        is_core = candidate_dir.name in core_ids
        try:
            if is_core and not candidate_dir.is_dir():
                raise PackValidationError(candidate_dir, "$", f"缺少核心语种包: {candidate_dir.name}")
            loaded = _load_single_pack(candidate_dir)
            if is_core and loaded.manifest.id != candidate_dir.name:
                raise PackValidationError(
                    candidate_dir / "pack.yaml",
                    "id",
                    f"核心语种包 ID 必须为 {candidate_dir.name}",
                )
            if loaded.manifest.id in packs:
                raise PackValidationError(
                    candidate_dir / "pack.yaml",
                    "id",
                    f"重复的语种包 ID: {loaded.manifest.id}",
                )
            for scenario in loaded.scenarios:
                if scenario.id in scenarios:
                    raise PackValidationError(
                        loaded.scenario_paths[scenario.id],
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


_INPUT_REGISTRY: dict[str, InputPlugin] = {}
INPUT_REGISTRY = MappingProxyType(_INPUT_REGISTRY)
_INPUT_REGISTRY_FROZEN = False
_REGISTRY_LOCK = RLock()
_TRUSTED_PLUGIN_MODULES: ContextVar[frozenset[str] | None] = ContextVar(
    "trusted_plugin_modules", default=None
)


def _add_input_plugin(registry: dict[str, InputPlugin], cls: type[InputPlugin]) -> None:
    instance = cls()
    if not isinstance(instance, InputPlugin):
        raise TypeError(f"{cls.__name__} 未实现 InputPlugin 协议")
    if instance.protocol_version != "1.0":
        raise ValueError(f"不支持的插件协议版本: {instance.protocol_version}")
    if instance.plugin_id in registry:
        raise ValueError(f"Duplicate plugin_id: {instance.plugin_id}")
    registry[instance.plugin_id] = instance


def register_input(cls: type[InputPlugin]) -> type[InputPlugin]:
    trusted_modules = _TRUSTED_PLUGIN_MODULES.get()
    if trusted_modules is not None:
        if cls.__module__ not in trusted_modules:
            raise ValueError(f"未配置为受信输入插件模块: {cls.__module__}")
    else:
        with _REGISTRY_LOCK:
            if _INPUT_REGISTRY_FROZEN:
                raise RuntimeError("INPUT_REGISTRY 已冻结，禁止运行期新增插件")
            _add_input_plugin(_INPUT_REGISTRY, cls)
    setattr(cls, "_lang_agent_input_plugin", True)
    return cls


def freeze_input_registry() -> MappingProxyType[str, InputPlugin]:
    global _INPUT_REGISTRY_FROZEN
    with _REGISTRY_LOCK:
        _INPUT_REGISTRY_FROZEN = True
        return INPUT_REGISTRY


def is_input_registry_frozen() -> bool:
    return _INPUT_REGISTRY_FROZEN


def reset_input_registry_for_tests() -> None:
    global _INPUT_REGISTRY_FROZEN
    with _REGISTRY_LOCK:
        _INPUT_REGISTRY.clear()
        _INPUT_REGISTRY_FROZEN = False


# [约束] 每个应用只从显式配置的受信模块创建插件实例，启动后返回独立的只读注册表。
def load_trusted_input_plugins(module_paths: tuple[str, ...]) -> MappingProxyType[str, InputPlugin]:
    registry: dict[str, InputPlugin] = {}
    token = _TRUSTED_PLUGIN_MODULES.set(frozenset(module_paths))
    try:
        for module_path in module_paths:
            module = importlib.import_module(module_path)
            classes = dict.fromkeys(
                candidate for candidate in vars(module).values()
                if isinstance(candidate, type)
                and candidate.__module__ == module_path
                and candidate.__dict__.get("_lang_agent_input_plugin") is True
            )
            for cls in classes:
                _add_input_plugin(registry, cls)
    finally:
        _TRUSTED_PLUGIN_MODULES.reset(token)

    with _REGISTRY_LOCK:
        if not _INPUT_REGISTRY_FROZEN:
            _INPUT_REGISTRY.clear()
            _INPUT_REGISTRY.update(registry)
            freeze_input_registry()
    return MappingProxyType(registry)
