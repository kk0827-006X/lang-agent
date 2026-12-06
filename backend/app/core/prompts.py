import json
import re
from pathlib import Path
from typing import Annotated, Any, NoReturn

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.pack_schemas import CefrLevel

RadarScore = Annotated[float, Field(ge=0, le=100)]
NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RadarScores(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    listening: RadarScore
    speaking: RadarScore
    vocabulary: RadarScore
    grammar: RadarScore
    pragmatics: RadarScore


class OnboardingEvalOutput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    cefr_level: CefrLevel
    radar: RadarScores
    weaknesses: Annotated[list[NonEmptyText], Field(min_length=1, max_length=6)]
    summary: NonEmptyText
    recommended_focus: NonEmptyText


# [导读] 渲染内置提示词模板，缺少变量时立即报错。
def render_prompt(prompts_dir: Path, template_name: str, context: dict[str, Any]) -> str:
    if not template_name or any(part in template_name for part in ("/", "\\", "..")):
        raise ValueError("模板名必须是提示词目录下的文件名")

    env = Environment(
        loader=FileSystemLoader(prompts_dir),
        undefined=StrictUndefined,
        autoescape=False,
    )
    return env.get_template(template_name).render(context)


def _reject_json_constant(value: str) -> NoReturn:
    raise ValueError(f"JSON 不允许数值 {value}")


def extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fenced = re.fullmatch(r"```json\s+(.*?)\s*```", text, flags=re.DOTALL)
    if fenced is not None:
        text = fenced[1]
    value = json.loads(text, parse_constant=_reject_json_constant)
    if not isinstance(value, dict):
        raise ValueError("模型结果必须是 JSON 对象")
    return value


def parse_onboarding_eval_json(raw_text: str) -> OnboardingEvalOutput:
    return OnboardingEvalOutput.model_validate(extract_json_object(raw_text))
