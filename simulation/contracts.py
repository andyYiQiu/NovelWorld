"""模型只交付本环节的判断，按严格类型进入主流程。"""
from typing import Annotated, Any, Literal
from pydantic import Field, RootModel
from inputs.state_fields import StrictRecord, Text, record


class Perception(StrictRecord):
    fact: Text
    sources: Annotated[list[Text], Field(min_length=1)]


class Plan(StrictRecord):
    views: dict[str, list[Perception]]  # 有机会的人及各自可知事实；可以不说话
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
    utterances: list[Text] = Field(default_factory=list)
    may_continue: bool = False
    take_custody: list[Text] = Field(default_factory=list, description="本人本次决定接收保管的物品，逐件摘取detail中的称呼。未来打算、询问、旁观不填")


class Recall(StrictRecord):
    keywords: Annotated[list[Text], Field(min_length=1, max_length=5)]


class Choice(RootModel[Action | Recall]):
    pass


class Recalled(StrictRecord):
    accessible: list[Text]


class Execution(StrictRecord):
    actual: Text
    listeners: list[list[Text]] = Field(default_factory=list, description="按实际说出的句序，每句列听清原话的人物编号。说了无人听清填空子表。")
    delivery_basis: dict[str, Text] = Field(default_factory=dict, description="异地或位置不明的听者编号及实际传声、通讯或相遇依据")
    received: dict[str, int] = Field(default_factory=dict, description="实际接管的物品编号 → 本人take_custody项序号，从1起")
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
    observation_sources: dict[str, list[Text]] = Field(default_factory=dict, description="接收人→逐条观察的执行人编号。只有一个执行人时默认来自该人。环境来源用environment/地点编号")
    changes: list[Change]


class Finding(StrictRecord):
    met: bool | None  # null = 证据不足
    batches: list[Annotated[int, Field(ge=0)]]
    reason: Text


class Verdict(Gate):
    fault: Literal["judgment", "objective", "personal"] = "judgment"
    affected_people: list[Text] = Field(default_factory=list)
    personal_fields: dict[str, list[Text]] = Field(default_factory=dict)
    goals: dict[str, Finding]


class Chapter(StrictRecord):
    source_groups: Annotated[list[Text], Field(min_length=1)]
    focus_batches: dict[str, list[int]] = Field(default_factory=dict)  # 组 → 本章详写的批次号；未列出的批次概括或略去
    reread_parts: list[int] = Field(default_factory=list, description="另需回读的已写部分序号，从1起")
    asset_ids: list[Text] = Field(default_factory=list, description="另需的人物、地点或物品编号，* 取本章各组完整设定与入口")
    title: str | None = Field(default=None, description="如需标题才填写，否则不显示标题")
    purpose: Text  # 作家对这一部分的构思
    summary: Text


class Outline(StrictRecord):
    theme: Text  # 作品关切
    structure: Text  # 作家自主决定的全篇写法
    chapters: Annotated[list[Chapter], Field(min_length=1)]
    revision_focus: str | None = Field(default=None, description="全篇通读修订必做。可另记希望重点回看的问题")


class StorySupport(StrictRecord):
    evidence: list[tuple[int, int, Annotated[list[int], Field(min_length=1)] | Literal["无事实"]]]


class StoryIssue(StrictRecord):
    line: int
    problem: Text


class StoryReview(RootModel[StoryIssue | StorySupport]):
    pass


class KnownFact(StrictRecord):
    fact: Text
    sources: list[Text]   # 本人的档案字段或本人起点状态字段（一条事实可对应多个字段）
    basis: Text    # 仅供世界核对本人为何可知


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


# 起点只选取已获准的本人事实，未形成的新决定留给人物行动。
OpeningFocus = record("OpeningFocus", [
    (key, list[Annotated[int, Field(ge=1)]], "本人起点事实序号")
    for key in Perspective.model_fields if key != "corrects"
])


class Alternative(StrictRecord):
    prefix_batches: Annotated[int, Field(ge=0)]
    opportunity: Text | None
    basis: Text


class Selection(StrictRecord):
    line: Text
    reason: Text
