from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator


def _validate_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("文本不能为空或仅包含空白")
    return value


NonBlankText = Annotated[str, AfterValidator(_validate_non_blank)]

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
    register_contrast: list[NonBlankText] = Field(default_factory=list)
    liaison_hints: bool = False
    allowed_card_types: list[CardType] = Field(min_length=1)


# [导读] 语种包（pack.yaml）严格结构模型，声明语种特性开关与默认纠错重点
class PackManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    schema_version: Literal["1.0"]
    id: NonBlankText
    language_key: LanguageKey
    locale: str = Field(pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
    display_name: NonBlankText
    features: PackFeatures
    default_coach_focus: list[ErrorCategory] = Field(min_length=1)

    # [约束] language_key 必须在 locale 前声明，确保校验时可以读取已校验的语言代码。
    @field_validator("locale")
    @classmethod
    def _validate_locale_language(cls, locale: str, info: ValidationInfo) -> str:
        language_key = info.data.get("language_key")
        if language_key is not None and locale.split("-", 1)[0].lower() != language_key:
            raise ValueError("locale 的语言代码必须与 language_key 一致")
        return locale


class PersonaConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    role: NonBlankText
    tone: NonBlankText
    forbid_rules: list[NonBlankText] = Field(default_factory=list)


class IntentExpressedCriteria(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["intent_expressed"]
    intent_id: NonBlankText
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

    id: NonBlankText
    name: NonBlankText
    goal: NonBlankText
    max_stage_turns: int = Field(ge=1)
    actor_instruction: NonBlankText
    exit_criteria: ExitCriteria


class FallbackVocabItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    term: NonBlankText
    sense_key: NonBlankText
    card_type: CardType
    meaning_native: NonBlankText


# [导读] 受控口语情景剧本（scenarios/*.yaml）校验模型，限制轮次上限、阶段和退出条件
class ScenarioManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    schema_version: Literal["1.0"]
    id: NonBlankText
    language_key: LanguageKey
    title: NonBlankText
    cefr_range: list[CefrLevel] = Field(min_length=2, max_length=2)
    max_rounds: int = Field(ge=1, le=30)
    persona: PersonaConfig
    stages: list[StageConfig] = Field(min_length=1)
    fallback_vocab: list[FallbackVocabItem] = Field(default_factory=list)


class FrenchLangMetaV1(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    part_of_speech: Literal["noun", "verb", "adj", "adv", "phrase", "other"]
    gender: Literal["m", "f", "none"] = "none"
    register_contrast: dict[NonBlankText, NonBlankText] | None = None
    verb_group_or_hint: NonBlankText | None = None

    @model_validator(mode="after")
    def validate_french_metadata(self) -> Self:
        if self.part_of_speech == "noun" and self.gender not in ("m", "f"):
            raise ValueError("法语名词必须标注阳性或阴性")
        if self.register_contrast is not None and not {"formal", "street"} <= self.register_contrast.keys():
            raise ValueError("法语语域对照必须包含 formal 和 street")
        return self


class EnglishLangMetaV1(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    part_of_speech: Literal["noun", "verb", "adj", "adv", "phrase", "other"]
    ipa_us: NonBlankText | None = None
    ipa_uk: NonBlankText | None = None
    collocations: list[NonBlankText] = Field(default_factory=list)
    variety_contrast: dict[NonBlankText, NonBlankText] | None = None

    @field_validator("variety_contrast")
    @classmethod
    def validate_variety_contrast(
        cls, value: dict[str, str] | None,
    ) -> dict[str, str] | None:
        if value is not None and not {"us", "uk"} <= value.keys():
            raise ValueError("美英表达对照必须包含 us 和 uk")
        return value
