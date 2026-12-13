"""从目录或只读 SQLite 快照读取同一份故事材料。"""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from inputs.RepositoryGroupFormat import FILE_MODELS, reference_after, validate_group_chain
from simulation.state import State


def _legacy_documents(db):
    docs = {}
    locations = {}
    for kind, key, raw in db.execute("SELECT asset_type, asset_id, data_json FROM assets"):
        if kind in ("role", "object"):
            docs[f"{kind}s/{key}/{kind}_info.json"] = raw
        elif kind == "location":
            locations[key] = json.loads(raw)
    docs["locations/locations.json"] = json.dumps(locations)
    for path, raw in db.execute("SELECT file_path,content_json FROM world_data"):
        docs[path] = ("\n".join(json.dumps(row) for row in json.loads(raw))
                      if path.endswith(".jsonl") else raw)
    sequence = []
    previous_node = None
    query = """SELECT g.node_id,g.group_id,g.data_json,s.data_json FROM event_groups g
               JOIN time_nodes n USING(node_id) JOIN state_snapshots s USING(node_id)
               ORDER BY n.node_order,g.group_order"""
    for node, gid, raw, snapshot in db.execute(query):
        if node != previous_node:
            state = State(json.loads(snapshot))
            previous_node = node
        world = state.world
        start = dict(group_id=gid, character_states=world["characters"], object_states=world["objects"],
                     location_states=world["locations"], relationship_states=world["relationships"])
        docs[f"groups/{gid}/state_before.json"] = json.dumps(start)
        group = json.loads(raw)
        group.pop("order", None)
        docs[f"groups/{gid}/group.json"] = json.dumps(group)
        sequence.append({"group_id": gid})
        # Within a legacy node, subsequent reference snapshots follow its group deltas.
        organizations = [r[0] for r in db.execute("SELECT asset_id FROM assets WHERE asset_type='organization'")]
        state.world = reference_after(start, group["state_changes"], organizations)
    count, = db.execute("SELECT count(*) FROM event_groups").fetchone()
    if count != len(sequence):
        raise ValueError("历史库事件组缺少节点或参照快照")
    source, = db.execute("SELECT source FROM repository_info").fetchone()
    docs["groups/sequence.json"] = json.dumps(dict(source=source, groups=sequence))
    return docs


def load(repo_dir):
    root = Path(repo_dir)
    if not root.exists():
        raise ValueError(f"repository 不存在：{root}")
    if root.is_symlink() or root.with_name(root.name+".incomplete.json").exists():
        raise ValueError("拒绝符号链接或标记为未完成的 repository")
    if root.is_file():
        with closing(sqlite3.connect(root.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "repository_documents" in tables:
                if dict(db.execute("SELECT key,value FROM repository_info")).get("format") != "1.5":
                    raise ValueError("repository_documents 需要 1.5 格式")
                docs = dict(db.execute("SELECT path,content FROM repository_documents"))
            else:
                docs = _legacy_documents(db)
    else:
        docs = {}
        for f in root.rglob("*"):
            if f.is_symlink():
                raise ValueError(f"repository 含符号链接：{f}")
            if f.suffix in (".json", ".jsonl") and f.is_file():
                docs[f.relative_to(root).as_posix()] = f.read_text(encoding="utf-8-sig")

    used = set()

    def unique_fields(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("故事材料含重复 JSON 字段")
        return obj

    def read(name, kind):
        if name not in docs:
            raise ValueError(f"{root}: 缺少 {name}")
        raw = docs[name].lstrip("\ufeff")
        used.add(name)
        value = ([json.loads(line, object_pairs_hook=unique_fields) for line in raw.splitlines() if line.strip()]
                 if name.endswith(".jsonl") else json.loads(raw, object_pairs_hook=unique_fields))
        for row in value if kind == "setting" else [value]:
            FILE_MODELS[kind].model_validate(row)
        return value

    seq = read("groups/sequence.json", "sequence")
    ids = [g["group_id"] for g in seq["groups"]]
    repo = dict(dir=str(root), source=seq["source"], group_ids=ids, groups={},
                locations=read("locations/locations.json", "locations"),
                worlds={"background": read("worlds/background/general.json","general"), "settings":read("worlds/settings/settings.jsonl","setting")})
    for kind in ("role","object"):
        assets = repo[kind+"s"] = {}
        for path in sorted(docs):
            if path.startswith(kind+"s/") and path.endswith("/"+kind+"_info.json"):
                row = read(path, kind+"-info")
                key = row[kind+"_code"]
                if path != f"{kind}s/{key}/{kind}_info.json" or key in assets:
                    raise ValueError(f"资产身份与路径不一致：{path}")
                assets[key] = row
    places = repo["locations"]
    for key, place in places.items():
        if key != place["location_code"]:
            raise ValueError("地点编号与索引不一致")
        parent, seen = key, set()
        while parent is not None:
            if parent in seen or parent not in places:
                raise ValueError(f"{key}: 地点层级循环或父地点不存在")
            seen.add(parent)
            parent = places[parent]["parent_location_id"]
    for gid in ids:
        group = read(f"groups/{gid}/group.json","group")
        start = read(f"groups/{gid}/state_before.json","state-before")
        if group["group_id"] != gid or start["group_id"] != gid:
            raise ValueError(f"{gid} 与事件组或参照前态身份不一致")
        for field, catalog in (("character_states","roles"),("location_states","locations"),("object_states","objects")):
            if start[field].keys() != repo[catalog].keys():
                raise ValueError(f"{gid}/{field} 与资产集合不一致")
        targets(group)
        for event in group["events"]:
            if (set(event["location_ids"]) - repo["locations"].keys() or set(event["object_ids"]) - repo["objects"].keys()
                    or any(p["role_code"] not in repo["roles"] for p in event["participants"])):
                raise ValueError(f"{gid}: 事件资产引用无效")
        repo["groups"][gid] = dict(events=group["events"], state_changes=group["state_changes"], state_before=start)
    if docs.keys() - used:
        raise ValueError(f"未识别的故事文档：{sorted(docs.keys() - used)}")
    snapshots = {g:row["state_before"] for g,row in repo["groups"].items()}
    tasks = {g:{"group_id":g,"events":row["events"],"state_changes":row["state_changes"]} for g,row in repo["groups"].items()}
    organizations = [v["setting_id"] for v in repo["worlds"]["settings"] if v["kind"] == "organization"]
    validate_group_chain(seq, snapshots, tasks, organizations, places)
    return repo


def targets(group):
    goals = {}
    for event in group["events"]:
        task = event["task_id"]
        required = event["required_results"]
        for i, result in enumerate(required or [None], 1):
            key = task if len(required) <= 1 else f"{task}/{i}"
            if key in goals:
                raise ValueError("重复事件编号会吞掉本组验收目标")
            goals[key] = {"event": event["todo"] if i == 1 else f"同 {task}/1",
                          "required_results": [result] if result else []}
    for section, changes in group["state_changes"].items():
        for n, change in enumerate(changes, 1):
            goals[f"{section}/{n}"] = {**change, "after_values": {
                k: v for k, v in change["after_values"].items() if v != {"inherit": True}}}
    if not goals:
        raise ValueError("本组缺少验收目标")
    return goals
