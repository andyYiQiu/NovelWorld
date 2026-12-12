"""每批先在候选状态上计算，验收后原子替换实验快照。"""
import json
from copy import deepcopy
from pathlib import Path
from inputs.state_fields import Character, Object, Location, Relation

MODELS = dict(characters=Character, objects=Object, locations=Location, relationships=Relation)
REL = ('subject_role_id', 'related_role_id', 'relationship_type')


class State:
    def __init__(self, start, organizations=()):
        self._organizations = tuple(organizations)
        self.ongoing = {}
        self.world = dict(story_seconds=0, characters=start['character_states'], objects=start['object_states'],
                          locations=start['location_states'], relationships=start['relationship_states'])
        self.subjective = {}
        self.opening_evidence = {}
        self.history = []
        self.drafts = {}
        self.progress = {}

    def resulting_world(self, changes):
        """应用状态变化；非法项直接跳过，绝不中断实验。"""
        world = deepcopy(self.world)
        seen = set()
        for change in changes:
            section, key, op = change.section, change.identity, change.operation
            if (section, key) in seen:
                continue
            seen.add((section, key))
            rows = world[section]
            if section == 'relationships':
                if not isinstance(key, tuple) or not all(p in world['characters'] for p in key[:2]):
                    continue
                if set(REL) & change.fields.keys():
                    continue
                row = next((r for r in rows if tuple(r[k] for k in REL) == key), None)
                if op == 'add' and row is None:
                    row = dict(zip(REL, key))
                    rows.append(row)
                elif row is None or op == 'add':
                    continue
                if op == 'remove' and not change.fields:
                    rows.remove(row)
                    continue
            else:
                if not isinstance(key, str) or key not in rows or op != 'update':
                    continue
                row = rows[key]
            if op == 'remove' or not change.fields:
                continue
            try:
                updated = MODELS[section].model_validate({**row, **change.fields}).model_dump()
            except Exception:
                continue
            pos = updated.get('position', {}).get('location_id')
            if pos is not None and pos not in world['locations']:
                continue
            bad = False
            for field in ('owner_ids', 'custodian_ids'):
                if set(updated.get(field) or []) - world['characters'].keys() - set(self._organizations):
                    bad = True
                    break
            if bad:
                continue
            if updated.get('container_id') and updated['container_id'] not in world['objects']:
                continue
            row.update(updated)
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
