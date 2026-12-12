"""模型只交付本环节的判断，按严格类型进入主流程。"""
from typing import Annotated, Any, Literal
from pydantic import Field, RootModel
from inputs.state_fields import StrictRecord, Text


class Plan(StrictRecord):
    views: dict[str, list[Text]]  # 有机会的人及各自可知事实；可以不说话
    environment: Text | None     # 世界本次尝试的客观措施
    prediction: Text
    rationale: Text  # 目标缺口、人物关切、竞争选择、措施和反馈判据
    continuations: list[Text] = Field(default_factory=list)
    recall_limits: dict[str, Text] = Field(default_factory=dict)  # 仅世界可读，有据的提取作用


class ReadHistory(StrictRecord):
    batches: Annotated[list[tuple[Text, int]], Field(min_length=1, max_length=8)]


class Scheduling(RootModel[Plan | ReadHistory]):
    pass


class Gate(StrictRecord):
    valid: bool
    reason: Text


class Action(StrictRecord):
    detail: Text
    intent: Text
    stop_before: Text
    understanding: Text
    may_continue: bool = False


class Recall(StrictRecord):
    keywords: Annotated[list[Text], Field(min_length=1, max_length=5)]


class Choice(RootModel[Action | Recall]):
    pass


class Recalled(StrictRecord):
    accessible: list[Text]


class Execution(StrictRecord):
    actual: Text
    utterances: list[Text]
    status: Literal["finished", "ongoing", "stopped"]
    seconds: Annotated[int, Field(ge=0)]


class Change(StrictRecord):
    section: Literal['characters', 'objects', 'locations', 'relationships']
    identity: str | tuple[str, str, str]
    operation: Literal['add', 'update', 'remove']
    fields: dict[str, Any]


class Outcome(StrictRecord):
    summary: Text
    elapsed_seconds: Annotated[int, Field(gt=0)]
    executions: dict[str, Execution]
    observations: dict[str, list[Text]]
    changes: list[Change]


class Finding(StrictRecord):
    met: bool | None  # null = 证据不足
    batches: list[Annotated[int, Field(gt=0)]]
    reason: Text


class Verdict(Gate):
    fault: Literal["judgment", "objective", "personal"] = "judgment"
    affected_people: list[Text] = Field(default_factory=list)
    personal_fields: dict[str, list[Text]] = Field(default_factory=dict)
    goals: dict[str, Finding]


class Chapter(StrictRecord):
    source_groups: Annotated[list[Text], Field(min_length=1)]
    focus_batches: dict[str, list[int]] = Field(default_factory=dict)  # 组 → 本章详写的批次号；未列出的批次概括或略去
    title: Text
    purpose: Text  # 本章创作设计：目的、视角、详略取舍、信息揭示次序、伏笔呼应
    summary: Text


class Outline(StrictRecord):
    theme: Text  # 立意：全书想表达什么、引发读者什么思考
    structure: Text  # 叙事设计：起承转合、节奏、悬念、倒叙/顺叙
    chapters: Annotated[list[Chapter], Field(min_length=1)]


class KnownFact(StrictRecord):
    fact: Text
    sources: list[Text]   # 本人的档案字段或本人起点状态字段（一条事实可对应多个字段）
    basis: Text    # 仅供世界核对本人为何可知


class Opening(StrictRecord):
    people: dict[str, list[KnownFact]]


class PersonFacts(StrictRecord):
    """单人起点可知事实列表（并行初始化用）。"""
    facts: list[KnownFact]


class Perspective(StrictRecord):
    personal_goals: list[Text]
    intentions: list[Text]
    urgency: list[Text]
    beliefs: list[Text]
    feelings: list[Text]
    needs: list[Text]
    commitments: list[Text]
    questions: list[Text]
    corrects: list[tuple[Text, int]] = Field(default_factory=list)

class Alternative(StrictRecord):
    prefix_batches: Annotated[int, Field(ge=0)]
    opportunity: Text | None
    basis: Text


class Selection(StrictRecord):
    line: Text
    reason: Text
