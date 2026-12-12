from inputs.repository import targets
from model.ModelClient import ask
from simulation.contracts import Finding, Gate, Outcome, Perspective, PersonFacts, Plan, Verdict, Scheduling, ReadHistory
from simulation.character import current


def initialize(client, repo, state):
    # 知情边界靠输入设计：起点档案逐人只给本人资料，不做事后审核。
    import re
    from concurrent.futures import ThreadPoolExecutor
    sources = {}
    for person, body in state.world["characters"].items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", person) or person not in repo["roles"]:
            raise ValueError("人物身份与档案不一致")  # 输入错误，保留
        sources[person] = {**{"profile." + k: v for k, v in repo["roles"][person].items()},
                           **{"state." + k: v for k, v in body.items()}}
    # 起点资料：逐人并行提取
    def extract_person(person):
        facts = ask(client, "提取此人起点本人已知的经历、生活条件、关系、技能和限制。"
                    "每条给出具体来源字段（一条事实可对应多个字段）以及当时可知依据；未知和未来内容不要交付。反例：资料里写『世界知道某事』或『他人如何评价某人』，不等于本人知道——只能提取明确属于本人的内容。",
                    sources[person], PersonFacts, label=f"人物初始化·起点资料·{repo['roles'][person]['role_name']}").facts
        return person, facts
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(sources)))) as pool:
        opening_people = dict(pool.map(extract_person, sources))
    state.opening_evidence = {p: [f.model_dump() for f in facts] for p, facts in opening_people.items()}
    state.subjective = {p: {"person_id": p, "name": repo["roles"][p]["role_name"], "known_at_start": [f.fact for f in facts],
                            "current": None, "history": []} for p, facts in opening_people.items()}
    # 初始主观：逐人并行
    def starting_mind(person):
        return ask(client, "依据本人起点可知事实形成初始主观状态。需要和意图出自本人；没有依据的经历、约定和纠正留空。",
                   state.subjective[person], Perspective, label=f"人物初始化·初始主观·{state.subjective[person]['name']}").model_dump()
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(sources)))) as pool:
        minds = dict(zip(sources, pool.map(starting_mind, sources)))
    for p, mind in minds.items():
        state.subjective[p]["current"] = mind


def assets(repo):
    return {key: repo[key] for key in ("worlds", "objects", "locations", "roles")}


def schedule(client, repo, group, state, remaining, alternative=None):
    goals = targets(group)
    gid = group["state_before"]["group_id"]
    previous = state.progress.get(gid, {}).get("goals", {})
    status = {key: previous.get(key, {"met": None, "batches": [], "reason": "尚待核实"}) for key in goals}
    material = {"goals": goals, "goal_status": status,
                "open_goals": [key for key, check in status.items() if check["met"] is not True], "objective_state": state.world,
                "assets": assets(repo), "personal_worlds": {p: current(v) for p, v in state.subjective.items()}, "authorized_ongoing": state.ongoing,
                "alternative_world_only": alternative,
                "group_events_world_only": group["events"], "group_progress": state.progress,
                "last_batches": [{k: v for k, v in row.items() if k not in ("recalls",)} for row in state.history[-3:]], "remaining_including_this_batch": remaining}
    instruction = ("世界从目标缺口和人物当前处境两端安排本批机会，确保模拟稳定收敛到验收条件。"
                   "先逐项对照 goals（要求）和 goal_status（当前状态），找出每个未满足目标的具体缺口：它还需要什么实际条件、当前阻碍是什么、上次尝试为什么没达成。"
                   "每个机会必须明确对应一个未满足目标和一个具体阻碍，并说明这个动作怎样直接改变该目标的状态或消除关键阻碍；不能安排与缺口无关的泛泛对话。"
                   "优先安排能直接满足 required_results 的机会；不可行时安排能消除关键阻碍、让下一步能直接满足的机会。剩余批数有限，避免只推进对话而不改变任何目标状态。"
                   "本批只安排凭批前已知信息就能决策的机会。并行/串行判断必须准确，否则违反真实因果：不同场景的人物完全并行。同一场景的人物，只有彼此独立、互不需要对方此刻先做什么的动作（各做各的事、互不影响）才可同批并行。同一场景里只要一方依赖另一方此刻或之后的回应或动作才能行动，就必须串行——包括对话问答（一方问/请对方，另一方听到后回答/照做）和物理先后（一方递/给，另一方看到后接/拿）：本批只安排先发生的那一方，另一方等听到、看到之后下一批才能行动，绝不能同批『没听到就问、没听到就答、没看到就接』。不预答同批新问题，不让同一人物同时执行两个新决定。"
                   "复盘上次措施是否落实、信息是否送达、人物怎样理解和选择、目标是否改变；区分拒绝和未获回应机会。不重复已做过的尝试，未解的阻碍和反馈要体现在本次安排上。普通交谈接续，独立且适合同步的机会共享批前状态。为每人只给其可感知或本人已知的事实；每人的 view 要把本批给该人的、能据此采取行动的具体事实（如某物待查看、某人此刻可被询问）放在最前面写清楚，让该人能据此形成行动，不要把它淹没在无关的零碎事实里。"
                   "rationale说明各缺口和具体条件如何影响本人选择、竞争响应、绕行成本与反馈判据。先比较直接机会与绕行的新增承诺、移动与回程代价。具备原授权、进度和停点且没有影响决定的新条件时列continuations，否则给新机会。仅有身体/认知事实支持时标记recall_limits。备选路径和失败经验只供本线规划，不能当作本线事实。预测、私密心理和目标留在世界侧。环境措施待执行。需要此前某批的完整记录才请求batches，返回后直接调度。"
                   "反例：某人的 view 只能写『看到甲把某物放到柜台』，不能写『乙内心犹豫』——后者是他人私密心理，绝不能进该人的 view。")
    material["history_index"] = [[r["group"], r["batch"]] for r in state.history]
    for attempt in range(2):  # 首次 + 1 次重新思考
        plan = ask(client, instruction, material, Scheduling, reasoning_effort="high", label="世界调度·缺口分析与安排").root
        if isinstance(plan, ReadHistory):
            requested = set(plan.batches)
            records = [r for r in state.history if (r["group"], r["batch"]) in requested]
            plan = ask(client, instruction, {**material, "requested_records": records}, Plan, reasoning_effort="high", label="世界调度·缺口分析与安排")
        # 过滤不可行动的人物，不中断
        for p in list(plan.views):
            if p not in state.world["characters"] or state.world["characters"][p]["life_status"] in ("dead", "not_born"):
                plan.views.pop(p, None)
        plan.continuations = [c for c in plan.continuations if c in plan.views and c in state.ongoing]
        plan.recall_limits = {k: v for k, v in plan.recall_limits.items() if k in plan.views}
        # 轻量审核：两类硬错误——未针对缺口、同场景问答错排成并行（不判知情/因果）
        open_goals = [k for k, v in status.items() if v["met"] is not True]
        if not open_goals or not (plan.views or plan.environment):
            return plan  # 无未满足目标，或无机会，无需审核
        gate = ask(client, "审查本批调度有无两类硬错误：①未针对缺口——安排的是不改变任何目标状态的空转机会；②并行/串行错误——同一场景里把有先后依赖的动作排成了并行（一方问/请另一方却让另一方同批回答/照做，或一方递/给却让另一方同批接/拿，即没听到就问、没看到就接，违反真实因果）。只拒绝这两类明显错误，不拒绝有争议的合法调度。",
                   {"goals": goals, "open_goals": open_goals, "candidate": plan.model_dump()}, Gate,
                   reasoning_effort="low", label="轻量审核·缺口与并行")
        if gate.valid:
            return plan
        # 审核没过：带上拒收意见，让世界重新思考安排
        material["prior_rejection"] = f"上一份安排被轻量审核判为有硬错误（原因：{gate.reason}）。请针对问题重新安排：要么对准未满足目标，要么把同场景的问答改成跨批串行。"
    raise ValueError("连续两次调度都未通过轻量审核")


def resolve(client, repo, state, plan, actions, revision=None):
    outcome = ask(client, "裁定本批实际经过。每项后果须来自已授权尝试和现实条件，止于人物停点。"
                  "summary保留真正发生的动作与原话。每个接收人仅记录实际可感知的结果。"
                  "共同时间只推进一次；executions逐人记录本批实际动作、原话、耗时与止步处。已授权但只完成一部分填ongoing；停止或条件变化需重选填stopped。changes只写实际状态变化，fields只写变化字段，关系identity为三元组。"
                  "反例：不能把『甲说完要求，乙当场回答』写成同一条 execution——乙的回答需要乙本人在本批有独立回合，否则甲的执行只能止于说完，status 填 stopped。未发生的不能写成已发生，段末才出现的回应不能倒灌到段首。"
                  "本批产生的新信息需要另一人物回答或重新决策时，该人物本批不得回应，裁定停在其动作完成处，回应留到下一批；未受此类变化影响的常规过程可连续结算。",
                  {"before": state.world, "assets": assets(repo), "revision": revision, "environment_attempt": plan.environment,
                   "views": plan.views, "attempts": actions, "prior_progress": {p: state.ongoing[p] for p in plan.continuations}}, Outcome, reasoning_effort="high", label="世界裁定·因果")
    # 过滤未知接收人，补齐缺失执行记录，不中断
    for p in list(outcome.observations):
        if p not in state.world['characters']:
            del outcome.observations[p]
    from simulation.contracts import Execution
    for p in actions:
        outcome.executions.setdefault(p, Execution(actual=actions[p]["detail"], utterances=[], status="finished", seconds=0))
    for p in list(outcome.executions):
        if p not in actions:
            del outcome.executions[p]
    after = state.resulting_world(outcome.changes)
    after["story_seconds"] += outcome.elapsed_seconds
    return outcome, after


def assess(client, goals, group_history, row, before, after, *, assets_used=None, revision=None):
    records = group_history + [row]
    facts = {r["batch"]: r["actual"] for r in records}
    verdict = ask(client, "复用已核准客观后果。逐人检查新认识前提是否限于本人先前认识及其收到的信息；允许误解。若反证指向客观后果填fault=objective；个人更新越界填personal并列affected_people及personal_fields中对应的本人字段名；判断自身缺证填judgment。"
                  "再逐目标对照本组实际证据及客观后态；计划和提议不可作已发生证据。"
                  "每个已满足项引用本组的实际批号，在reason中标明实际依据、未解除的阻碍或相反证据。证据不足填null，有证据尚未实现填false。合法但未达标可提交。"
                  "反例：只有当 actual_by_batch 里某批的 actual 明确写明了目标对应的状态变化，才能引用该批号作为达标证据；plan 里的机会、人物提议或预测都不能当作『已发生』的证据，缺证只能填 null，不能填 true。",
                  {"goals": goals, "actual_by_batch": facts, "current_batch": row["batch"],
                   "participant_experience": row.get("participant_experience", {}),
                   "choice_authorizations": row.get("attempts", {}),
                   "before": before, "after": after, "sources": assets_used, "prior_issue": revision}, Verdict, reasoning_effort="high", label="目标验收")
    # 补齐缺失目标、过滤非法批次引用，不中断
    for key in goals:
        verdict.goals.setdefault(key, Finding(met=None, batches=[], reason="验收未覆盖"))
    for key in list(verdict.goals):
        if key not in goals:
            del verdict.goals[key]
    for finding in verdict.goals.values():
        finding.batches = [b for b in finding.batches if b in facts]
        if finding.met and not finding.batches:
            finding.met = None
    return verdict
