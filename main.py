"""入口。每条线只使用已提交的模拟状态。无指纹、无续跑、无文件锁、无账本。"""
import argparse
import json
import sys
from copy import deepcopy
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from common.NovelRestoreConfig import NovelRestoreConfig
from model.ModelClient import ModelClient, ModelResponseError, ask
from inputs.repository import load, targets
from simulation.state import State
from simulation.world import initialize, schedule, resolve, assess, assets, InvalidExecution
from simulation.character import act, interpret, current
from simulation.contracts import Alternative, Selection
from narration.narrator import narrate, writing_batch, writing_context


def progress(message):
    print(message, flush=True)


def failure(error):
    print(f"实验环节停止：{error}", flush=True)
    return {"status": "request_failed" if isinstance(error, ModelResponseError) else "invalid_delivery", "reason": str(error)}


def parallel(people, fn):
    if not people:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(people))) as pool:
        return dict(zip(people, pool.map(fn, people)))


def finish_batch(client, repo, gid, batch, state, plan, actions, recalls, goals, history, repairs):
    try:
        outcome, after = resolve(client, repo, state, plan, actions)
    except InvalidExecution as exc:
        if not repairs:
            raise
        repairs -= 1
        progress(f"裁定局部修正｜{exc}")
        outcome, after = resolve(client, repo, state, plan, actions,
                                 {"reason": str(exc), "candidate": exc.candidate})
    row = dict(group=gid, batch=batch, plan=plan.model_dump(), attempts=actions,
               actual=outcome.model_dump(mode="json"), recalls=recalls,
               time_window=[state.world["story_seconds"], after["story_seconds"]])
    if not history:
        row["entry_state"] = state.world
    heard = {}
    for speaker, result in outcome.executions.items():
        lines = actions[speaker]["utterances"][:len(result.listeners)]
        row["actual"]["executions"][speaker]["utterances"] = lines
        for line, listeners in zip(lines, result.listeners):
            for listener in dict.fromkeys(listeners):
                if listener != speaker:
                    heard.setdefault(listener, []).append({"speaker": speaker, "text": line})
    recipients = sorted(plan.views.keys() | heard.keys() | {p for p, obs in outcome.observations.items() if obs})
    experiences = {p: dict(group=gid, batch=batch, perception=[f.fact for f in plan.views.get(p, [])],
                           heard=heard.get(p, []), spoken=row["actual"]["executions"].get(p, {}).get("utterances", []),
                           own_attempt=actions.get(p), observations=outcome.observations.get(p, []),
                           recall=recalls[p]["delivered"] if p in recalls else [])
                   for p in recipients}
    def update(p):
        try:
            return interpret(client, state.subjective[p], experiences[p], None)
        except ValueError as error:
            return error

    perspectives = parallel(recipients, update)
    for p, value in perspectives.items():
        if isinstance(value, ValueError):
            if not repairs:
                raise value
            repairs -= 1
            perspectives[p] = interpret(client, state.subjective[p], experiences[p],
                                        "按本人原材料重新交付完整主观状态，纠正编号仅引用本人经历。")
    row["participant_experience"] = {p: {
        "name": state.subjective[p]["name"], "perceived": experiences[p]["perception"],
        "heard": experiences[p]["heard"], "spoken": experiences[p]["spoken"],
        "understood_before": state.subjective[p]["current"],
        "decision_understanding": (actions[p]["understanding"] if p in actions and p not in plan.continuations else None),
        "recalled": experiences[p]["recall"],
        "recall_sources": [[e["group"], e["batch"]] for e in recalls.get(p, {}).get("originals", [])],
        "interpreted_after": perspectives[p]} for p in recipients}
    item_ids = {k for e in repo["groups"][gid]["events"] for k in e["object_ids"]}
    item_ids.update(c.identity for c in outcome.changes if c.section == "objects")
    item_ids.update(k for facts in plan.views.values() for f in facts for k in f.sources if k in repo["objects"])
    sources = {"environment_attempt": plan.environment, "personal_preconditions": {p: current(state.subjective[p]) for p in recipients},
               "objects": {k: repo["objects"][k] for k in sorted(item_ids)},
               "rules": [s for s in repo["worlds"]["settings"] if s["kind"] == "rule"]}
    verdict = assess(client, goals, history, row, state.world, after, assets_used=sources, repairs=repairs)
    return outcome, after, row, experiences, perspectives, verdict


def simulate_group(cfg, client, repo, gid, state, directory, prefix, alternative, initial_plan=None):
    group = repo["groups"][gid]
    goals = targets(group)
    history = [r for r in state.history if r["group"] == gid]
    checkpoints = {len(history): deepcopy(state)} if prefix else {}
    for batch in range(len(history) + 1, cfg.max_batches + 1):
        print(f"{directory.name} {gid} 第{batch}/{cfg.max_batches}批", flush=True)
        try:
            plan = initial_plan or schedule(client, repo, group, state, cfg.max_batches - batch + 1, alternative, getattr(cfg, "content_repairs", 1))
            initial_plan = None
            alternative = None
            if not plan.views and plan.environment is None:
                state.progress.setdefault(gid, {}).update(status="no_opportunity", batch=batch, reason=plan.rationale)
                break

            def choose(p):
                if p in plan.continuations:
                    return state.ongoing[p]["authorization"], None
                result = act(client, state.subjective[p], [f.fact for f in plan.views[p]], plan.recall_limits.get(p),
                             state.world["characters"][p], state._recall.setdefault(p, {}))
                print(f"  【{state.subjective[p]['name']} 行动】{result[0]['detail']}", flush=True)
                return result
            progress(f"{gid} 第{batch}批｜调度已批准，行动人物 {list(plan.views)}，续行 {plan.continuations}")
            print(f"  【世界安排】{plan.rationale}", flush=True)
            for p, facts in plan.views.items():
                print(f"    · {state.subjective[p]['name']} 可感知：{('；'.join(f.fact for f in facts)) if facts else '（无）'}", flush=True)
            if plan.environment:
                print(f"    · 环境措施：{plan.environment}", flush=True)
            choices = parallel(list(plan.views), choose)
            actions = {p: a for p, (a, _) in choices.items()}
            recalls = {p: r for p, (_, r) in choices.items() if r is not None}
            outcome, after, row, experiences, perspectives, verdict = finish_batch(
                client, repo, gid, batch, state, plan, actions, recalls, goals, history, getattr(cfg, "content_repairs", 1))
            print(f"  【本批经过】{outcome.summary}", flush=True)
            recipients = sorted(experiences)
        except (ValueError, ModelResponseError) as exc:
            state.progress.setdefault(gid, {}).update(batch=batch, **failure(exc))
            break
        state.world = after
        for p, result in outcome.executions.items():
            if result.status == "ongoing":
                state.ongoing[p] = dict(authorization=actions[p], progress=result.actual,
                                        origin=state.ongoing[p]["origin"] if p in plan.continuations else [gid, batch])
            else:
                state.ongoing.pop(p, None)
        for p in actions.keys() - set(plan.continuations):
            state._waiting_turns.pop(p, None)
        for p in recipients:
            if experiences[p]["heard"]:
                # 即使本批也行动，刚听到的话仍需下批才有机会回应。
                state._waiting_turns[p] = [gid, batch, sorted({h["speaker"] for h in experiences[p]["heard"]})]
            state.subjective[p]["current"] = perspectives[p]
            state.subjective[p]["history"].append({**experiences[p], "interpretation": perspectives[p]})
        row["assessment"] = verdict.model_dump()
        history.append(row)
        state.history.append(row)
        done = all(f.met is True for f in verdict.goals.values())
        state.progress[gid] = dict(status="achieved" if done else "incomplete", batch=batch,
                                   goals=row["assessment"]["goals"])
        if done:
            state.drafts[gid] = [writing_batch({**r["actual"], "batch": r["batch"], "time_window": r["time_window"]},
                                               r["participant_experience"]) for r in history]
            state.drafts[gid][0]["context"] = {
                "entry_state": history[0]["entry_state"],
                **({"setting_material": writing_context(repo)} if len(state.drafts) == 1 else {})}
        state.save(directory)
        print(f"{gid} 第{batch}批已提交；目标满足 {sum(f.met is True for f in verdict.goals.values())}/{len(verdict.goals)}", flush=True)
        for key, finding in verdict.goals.items():
            progress(f"  目标 {key}｜{'满足' if finding.met is True else '未满足' if finding.met is False else '证据不足'}｜{finding.reason}")
        if done:
            progress(f"{gid} 已验收，组草稿已冻结")
            break
        if prefix and batch < cfg.max_batches:
            checkpoints[batch] = deepcopy(state)
    state.save(directory)
    return checkpoints


def run(cfg):
    if type(cfg.max_batches) is not int or not 1 <= cfg.max_batches <= 20:
        raise ValueError("每组批数须在1至20之间")
    capacity = getattr(cfg, "extra_branches", 0)
    if type(capacity) is not int or capacity < 0:
        raise ValueError("追加尝试次数须为非负整数")
    repairs = getattr(cfg, "content_repairs", 1)
    if type(repairs) is not int or repairs not in (0, 1):
        raise ValueError("调度最多一次内容修正")
    if type(getattr(cfg, "explore_at_entry", False)) is not bool:
        raise ValueError("explore_at_entry须为布尔值")
    root = Path(cfg.run_directory).resolve()
    source_path = Path(cfg.repository).resolve()
    if root.is_relative_to(source_path):
        raise ValueError("实验输出须位于 repository 之外")
    repo = load(cfg.repository)
    state = State(repo["groups"][repo["group_ids"][0]]["state_before"],
                  [v["setting_id"] for v in repo["worlds"]["settings"] if v["kind"] == "organization"], repo["locations"])
    client = ModelClient(cfg.model)
    root.mkdir(parents=True, exist_ok=False)
    try:
        return execute(cfg, client, repo, state, root, capacity)
    finally:
        if isinstance(getattr(client, "calls", None), int):
            progress(f"本次进程共发送 {client.calls} 次请求，已报告 {client.charged} token")


def execute(cfg, client, repo, state, root, capacity):
    progress(f"初始化｜共 {len(repo['roles'])} 人，{len(repo['group_ids'])} 个事件组；每组最多 {cfg.max_batches} 批")
    try:
        initialize(client, repo, state)
    except (ValueError, ModelResponseError) as exc:
        state.progress["opening"] = failure(exc)
        state.save(root)
        return 2
    print("  ── 起点档案 ──", flush=True)
    for p, subj in state.subjective.items():
        known = '；'.join(subj['known_at_start']) if subj['known_at_start'] else '（无）'
        print(f"  【{subj['name']} 起点已知】{known}", flush=True)
    print("  ── 初始主观 ──", flush=True)
    for p, subj in state.subjective.items():
        cur = subj['current'] or {}
        goals = '；'.join(cur.get('personal_goals', [])) or '无'
        intent = '；'.join(cur.get('intentions', [])) or '无'
        needs = '；'.join(cur.get('needs', [])) or '无'
        print(f"  【{subj['name']}】目标：{goals}｜意图：{intent}｜需求：{needs}", flush=True)
    state.save(root)
    completed = {}
    pending = [(state, root, 0, None)]
    created = 0
    while pending:
        state, directory, start, alternative = pending.pop()
        directory.mkdir(parents=True, exist_ok=True)
        state.save(directory)
        if alternative is not None:
            (directory / "branch.json").write_text(json.dumps(alternative, ensure_ascii=False, indent=2), encoding="utf-8")
        for index in range(start, len(repo["group_ids"])):
            gid = repo["group_ids"][index]
            progress(f"事件组 {index + 1}/{len(repo['group_ids'])} · {gid}｜开始，分支 {directory.name}")
            entry_mode = getattr(cfg, "explore_at_entry", False)
            can_branch = created < capacity
            entry = can_branch and entry_mode and alternative is None
            initial_plan = None
            if entry:
                try:
                    group = repo["groups"][gid]
                    initial_plan = schedule(client, repo, group, state, cfg.max_batches, repairs=getattr(cfg, "content_repairs", 1))
                    choice = ask(client, "只依据组入口实际条件提出与原安排实质不同的另一种机会；无适当替代填null。前缀为0。",
                                 {"state": state.world, "personal": {p: current(v) for p, v in state.subjective.items()},
                                  "original_opportunity": initial_plan.model_dump(), "assets": assets(repo),
                                  "goals": targets(group)}, Alternative)
                    if choice.opportunity and choice.prefix_batches != 0:
                        raise ValueError("组入口只能从第零批另开分支")
                except (ValueError, ModelResponseError) as exc:
                    state.progress[gid] = failure(exc)
                    state.save(directory)
                    break
                if choice.opportunity:
                    created += 1
                    pending.append((deepcopy(state), root / f"line-{created}", index, {**choice.model_dump(),
                                    "group": gid, "parent": str(directory.relative_to(root)), "mode": "entry"}))
            checkpoints = simulate_group(cfg, client, repo, gid, state, directory, created < capacity, alternative, initial_plan)
            alternative = None
            if gid in state.drafts:
                continue
            if created < capacity and state.progress[gid]["status"] == "incomplete":
                try:
                    choice = ask(client, "本组合法但额度用尽。诊断失效原因，选择一个已提交前缀及不同机会；无路可走则填null。",
                                 {"goals": targets(repo["groups"][gid]), "available_prefixes": sorted(checkpoints),
                                  "failed_attempt": [r for r in state.history if r["group"] == gid]}, Alternative)
                    if choice.opportunity and choice.prefix_batches not in checkpoints:
                        raise ValueError("探索引用的前缀不在本次可选的已提交断点中")
                    if choice.opportunity:
                        created += 1
                        pending.append((checkpoints[choice.prefix_batches], root / f"line-{created}", index,
                                        {**choice.model_dump(), "group": gid, "parent": str(directory.relative_to(root)), "mode": "exhausted"}))
                except (ValueError, ModelResponseError) as exc:
                    state.progress[gid]["exploration_issue"] = failure(exc)
                    state.save(directory)
            break
        else:
            completed[str(directory.relative_to(root))] = (state.drafts, state.progress)
    if not completed:
        return 2
    selected = next(iter(completed)) if len(completed) == 1 else None
    try:
        if len(completed) > 1:
            decision = ask(client, "只在完整合格线中选一条。作为作家，判断哪条实际经过最值得写成小说。",
                           {"lines": {k: v[0] for k, v in completed.items()}}, Selection)
            if decision.line not in completed:
                raise ValueError("只能选择完整合格线")
            selected = decision.line
        drafts, group_progress = completed[selected]
        story = narrate(client, drafts, directory=root)
    except (ValueError, ModelResponseError) as exc:
        report = {"eligible_lines": list(completed), "selected_line": selected, **failure(exc)}
        (root / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 2
    story_path = root / "story.md"
    if story_path.exists() and story_path.read_text(encoding="utf-8") != story:
        raise ValueError("已存在不同的正文，保留原文件")
    temporary = root / "story.tmp"
    temporary.write_text(story, encoding="utf-8")
    temporary.replace(story_path)
    evaluation = root / "evaluation.tmp"
    evaluation.write_text(json.dumps({"selected_line": selected, "groups": group_progress},
                                     ensure_ascii=False, indent=2), encoding="utf-8")
    evaluation.replace(root / "evaluation.json")
    progress(f"实验完成｜小说已保存到 {story_path}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="NovelWorld 科研模拟")
    ap.add_argument("--config", required=True)
    args = ap.parse_args(argv)
    try:
        cfg = NovelRestoreConfig.load(args.config)
        return run(cfg)
    except (OSError, ValueError, KeyError) as error:
        print(f"实验启动或读取失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
