from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field

CefrLevel = Literal["A1", "A2", "B1", "B2", "C1", "C2"]
LanguageKey = Literal["en", "fr"]
CardType = Literal["word", "phrase", "collocation", "pattern"]
ErrorCategory = Literal[
    "grammar",
    "vocab_choice",
    "collocation",
    "gender_agreement",
    "register",
    "code_switch",
]

CEFR_ORDER: dict[CefrLevel, int] = {
    "A1": 1,
    "A2": 2,
    "B1": 3,
    "B2": 4,
    "C1": 5,
    "C2": 6,
}


class PackFeatures(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    gender_color_coding: bool = False
    register_contrast: list[str] = Field(default_factory=list)
    liaison_hints: bool = False
    allowed_card_types: list[CardType] = Field(min_length=1)


# [导读] 语种包（pack.yaml）严格结构模型，声明语种特性开关与默认纠错重点
class PackManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    schema_version: Literal["1.0"]
    id: str = Field(min_length=1)
    language_key: LanguageKey
    locale: str = Field(min_length=2)
    display_name: str = Field(min_length=1)
    features: PackFeatures
    default_coach_focus: list[ErrorCategory] = Field(min_length=1)


class PersonaConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    role: str = Field(min_length=1)
    tone: str = Field(min_length=1)
    forbid_rules: list[str] = Field(default_factory=list)


class IntentExpressedCriteria(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["intent_expressed"]
    intent_id: str = Field(min_length=1)
    min_stage_turns: int = Field(ge=1)


class TargetUsedCriteria(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["target_used"]
    min_hits: int = Field(ge=1)
    min_stage_turns: int = Field(ge=1)


class MinTurnsOnlyCriteria(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["min_turns_only"]
    min_stage_turns: int = Field(ge=1)


ExitCriteria = Annotated[
    IntentExpressedCriteria | TargetUsedCriteria | MinTurnsOnlyCriteria,
    Field(discriminator="type"),
]


class StageConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    max_stage_turns: int = Field(ge=1)
    actor_instruction: str = Field(min_length=1)
    exit_criteria: ExitCriteria


class FallbackVocabItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    term: str = Field(min_length=1)
    sense_key: str = Field(min_length=1)
    card_type: CardType
    meaning_native: str = Field(min_length=1)


# [导读] 受控口语情景剧本（scenarios/*.yaml）校验模型，限制轮次上限、阶段和退出条件
class ScenarioManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    schema_version: Literal["1.0"]
    id: str = Field(min_length=1)
    language_key: LanguageKey
    title: str = Field(min_length=1)
    cefr_range: list[CefrLevel] = Field(min_length=2, max_length=2)
    max_rounds: int = Field(ge=1, le=30)
    persona: PersonaConfig
    stages: list[StageConfig] = Field(min_length=1)
    fallback_vocab: list[FallbackVocabItem] = Field(default_factory=list)


class FrenchLangMetaV1(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    part_of_speech: Literal["noun", "verb", "adj", "adv", "phrase", "other"]
    gender: Literal["m", "f", "none"] = "none"
    register_contrast: dict[str, str] | None = None
    verb_group_or_hint: str | None = None


class EnglishLangMetaV1(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    part_of_speech: Literal["noun", "verb", "adj", "adv", "phrase", "other"]
    ipa_us: str | None = None
    ipa_uk: str | None = None
    collocations: list[str] = Field(default_factory=list)
