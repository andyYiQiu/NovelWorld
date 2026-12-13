"""Repository 1.5 事件组契约；旧1.4输入单独兼容，不重解释历史。

沿用四类状态和 after_values，取消时间节点。入口快照属于参考线，
不得用于重置实际模拟线。此模块只作结构及参考状态连续性校验。
"""
from typing import Annotated

from pydantic import Field

from inputs.RepositoryFormat import (
    ID, Changes, Event, FILE_MODELS as LEGACY_FILE_MODELS, KINDS, record,
)
from simulation.state import REL, State
from simulation.contracts import Change

GroupIndex = record('GroupIndex', [
    ('group_id', ID, '事件组稳定编号及目录名；整本唯一。'),
])
Sequence = record('GroupSequence', [
    ('source', ID, '中性输入包身份，与根目录名一致。'),
    ('groups', Annotated[list[GroupIndex], Field(min_length=1)],
     '全书唯一执行顺序，按数组顺序排列；没有外层节点和重复 order。'),
])
GroupSnapshot = record('GroupSnapshot', [
    ('group_id', ID, '本入口快照所属事件组。'),
    *[(name, list[model] if identifier is None else dict[ID, model],
       '本组入口已成立的状态；完整保留未知值，不包含本组未来结果。')
      for name, _, identifier, model in KINDS.values()],
])
GroupTask = record('GroupTask', [
    ('group_id', ID, '所属事件组；与目录、顺序索引及快照一致。'),
    ('events', Annotated[list[Event], Field(min_length=1)],
     '本组共同开始模拟的事件；数组顺序不表示因果先后。'),
    ('state_changes', Changes, '本组唯一状态变化；应用于本组入口得到参考目标状态。'),
])
FILE_MODELS = {k: v for k, v in LEGACY_FILE_MODELS.items()
               if k not in {'timeline', 'state-before', 'todolist'}}
FILE_MODELS.update({'sequence': Sequence, 'state-before': GroupSnapshot, 'group': GroupTask})


def reference_after(start, raw_delta, organizations=(), locations=None):
    state = State(start, organizations, locations)
    changes = []
    for section, (_, key, identifier, _) in KINDS.items():
        for row in raw_delta[key]:
            identity = row[identifier] if identifier else tuple(row[k] for k in REL)
            fields = {k:v for k,v in row["after_values"].items() if v != {"inherit":True}}
            changes.append(Change(section=section if identifier else "relationships", identity=identity,
                                  operation=row.get("operation","update"), fields=fields))
    return state.resulting_world(changes)


def validate_group_chain(sequence, snapshots, tasks, organizations=(), locations=None):
    """校验独立解析的数据并回放；不推断20批语义可完成性、不修改输入。"""
    sequence = Sequence.model_validate(sequence)
    ids = [row.group_id for row in sequence.groups]
    if len(set(ids)) != len(ids):
        raise ValueError('事件组编号重复')
    if set(snapshots) != set(ids) or set(tasks) != set(ids):
        raise ValueError('快照与任务必须恰好覆盖顺序索引中的全部事件组')
    previous = None
    event_ids = set()
    for identity in ids:
        snapshot = GroupSnapshot.model_validate(snapshots[identity])
        task = GroupTask.model_validate(tasks[identity])
        if snapshot.group_id != identity or task.group_id != identity:
            raise ValueError(f'{identity}: 快照或任务的事件组归属不匹配')
        raw = snapshot.model_dump(mode='json')
        state = State(raw, organizations, locations).world
        state["relationships"] = sorted(state["relationships"], key=lambda r:tuple(r[k] for k in REL))
        if previous is not None and state != previous:
            raise ValueError(f'{identity}: 入口快照不等于前组参考出口；不得隐式重置状态')
        people = set()
        for event in task.events:
            if event.task_id in event_ids:
                raise ValueError(f'{identity}: 事件编号重复 {event.task_id}')
            event_ids.add(event.task_id)
            for person in event.participants:
                if person.role_code in people:
                    raise ValueError(f'{identity}: 同组重复参与者 {person.role_code}')
                people.add(person.role_code)
        previous = reference_after(raw, tasks[identity]["state_changes"], organizations, locations)
        previous["relationships"] = sorted(previous["relationships"], key=lambda r:tuple(r[k] for k in REL))
    return previous
