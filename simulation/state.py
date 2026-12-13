"""每批先在候选状态上计算，验收后原子替换实验快照。"""
import json
from copy import deepcopy
from pathlib import Path
from inputs.state_fields import Character, Object, Location, Relation

MODELS = dict(characters=Character, objects=Object, locations=Location, relationships=Relation)
REL = ('subject_role_id', 'related_role_id', 'relationship_type')


class State:
    def __init__(self, start, organizations=(), locations=None):
        self._parents = {k: v["parent_location_id"] for k, v in (locations or {}).items()}
        self._organizations = tuple(organizations)
        self._waiting_turns = {}
        self._recall = {}
        self.ongoing = {}
        self.world = dict(story_seconds=0, characters=start['character_states'], objects=start['object_states'],
                          locations=start['location_states'], relationships=start['relationship_states'])
        self._validate_objects(self.world)
        self.subjective = {}
        self.opening_evidence = {}
        self.history = []
        self.drafts = {}
        self.progress = {}

    def _validate_objects(self, world, *, transfer=False):
        """在整批补丁应用后核对容器链，允许上下级地点及不明位置。"""
        objects = world["objects"]
        for key, item in objects.items():
            seen = {key}
            parent = item["container_id"]
            place = item["position"]["location_id"]
            if place is not None and place not in world["locations"]:
                raise ValueError(f"{key} 位置不存在：{place}")
            before = self.world["objects"][key]
            while parent:
                if parent in seen or parent not in objects:
                    raise ValueError(f"{key} 容器循环或不存在：{parent}")
                seen.add(parent)
                outer = objects[parent]
                other = outer["position"]["location_id"]
                if place and other and not self.related_places(place, other):
                    raise ValueError(f"{key} 与容器 {parent} 所在地点冲突")
                if transfer and parent == before["container_id"]:
                    old, new = before["custodian_ids"], item["custodian_ids"]
                    held = outer["custodian_ids"]
                    if (old and new and held and set(old).intersection(held)
                            and set(new).isdisjoint(held) and set(old) != set(new)
                            and set(held) == set(self.world["objects"][parent]["custodian_ids"] or [])):
                        raise ValueError(f"{key} 仍在原保管人控制的 {parent} 内，仅改保管人缺少交接依据")
                parent = outer["container_id"]

    def related_places(self, a, b):
        return bool(a and b and (a == b or self._inside(a, b) or self._inside(b, a)))

    def _inside(self, place, ancestor):
        seen = set()
        while place and place not in seen:
            seen.add(place)
            place = self._parents.get(place)
            if place == ancestor:
                return True
        return False

    def resulting_world(self, changes):
        """应用状态变化；非法项不得进入已提交经过。"""
        world = deepcopy(self.world)
        seen = set()
        for change in changes:
            section, key, op = change.section, change.identity, change.operation
            if (section, key) in seen:
                raise ValueError(f"无效状态变化 {section}/{key} ({op})")
            seen.add((section, key))
            rows = world[section]
            if section == 'relationships':
                if not isinstance(key, tuple) or not all(p in world['characters'] for p in key[:2]):
                    raise ValueError(f"无效状态变化 {section}/{key} ({op})")
                if set(REL) & change.fields.keys():
                    raise ValueError(f"无效状态变化 {section}/{key} ({op})")
                row = next((r for r in rows if tuple(r[k] for k in REL) == key), None)
                if op == 'add' and row is None:
                    row = dict(zip(REL, key))
                elif row is None or op == 'add':
                    raise ValueError(f"无效状态变化 {section}/{key} ({op})")
                if op == 'remove' and not change.fields:
                    rows.remove(row)
                    continue
            else:
                if not isinstance(key, str) or key not in rows or op != 'update':
                    raise ValueError(f"无效状态变化 {section}/{key} ({op})")
                row = rows[key]
            if op == 'remove' or not change.fields:
                raise ValueError(f"无效状态变化 {section}/{key} ({op})")
            updated = MODELS[section].model_validate({**row, **change.fields}).model_dump()
            pos = updated.get('position', {}).get('location_id')
            if pos is not None and pos not in world['locations']:
                raise ValueError(f"无效状态变化 {section}/{key} ({op})")
            bad = False
            for field in ('owner_ids', 'custodian_ids'):
                if set(updated.get(field) or []) - world['characters'].keys() - set(self._organizations):
                    bad = True
                    break
            if bad:
                raise ValueError(f"无效状态变化 {section}/{key} ({op})")
            if updated.get('container_id') and updated['container_id'] not in world['objects']:
                raise ValueError(f"无效状态变化 {section}/{key} ({op})")
            row.update(updated)
            if op == "add":
                rows.append(row)
        self._validate_objects(world, transfer=True)
        return world

    def save(self, directory):
        path = Path(directory, 'state.json')
        temporary = path.with_suffix('.tmp')
        revision = Path('snapshots', str(len(self.history)))
        people = {p: str(revision / "people" / (p + ".json")) for p in self.subjective}
        files = {"objective": str(revision / "objective.json"), "people": people}
        records = {files["objective"]: self.world}
        records.update({filename: self.subjective[p] for p, filename in people.items()})
        for filename, data in records.items():
            output = directory / filename
            output.parent.mkdir(parents=True, exist_ok=True)
            if not output.exists():
                tmp = output.with_suffix('.tmp')
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                tmp.replace(output)
        temporary.write_text(json.dumps({**{k:v for k,v in vars(self).items() if not k.startswith("_")}, "state_files": files}, ensure_ascii=False, indent=2),
                             encoding='utf-8')
        temporary.replace(path)
