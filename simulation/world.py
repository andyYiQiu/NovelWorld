from inputs.RepositoryFormat import KINDS
from simulation.state import REL
from inputs.repository import targets
from model.ModelClient import ask
from simulation.contracts import Finding, Gate, Outcome, OpeningFocus, PersonFacts, Plan, Verdict, Scheduling, ReadHistory
from simulation.character import current


def initialize(client, repo, state):
    # 逐人提取，汇总后独立核准，再建立个人认识。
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
        facts = ask(client, "提取此人起点本人已知的经历、生活条件、关系、技能和限制。本人已有的意愿、情感、顾虑、需要和约定各自成条，保留时点和不确定性。"
                    "每条从输入键中原样选择来源字段（profile.* 或 state.*）（一条事实可对应多个字段）以及当时可知依据；未知和未来内容不要交付。反例：资料里写『世界知道某事』或『他人如何评价某人』，不等于本人知道——只能提取明确属于本人的内容。",
                    sources[person], PersonFacts, label=f"人物初始化·起点资料·{repo['roles'][person]['role_name']}").facts
        for fact in facts:
            if not fact.sources or set(fact.sources) - sources[person].keys():
                raise ValueError(f"{person} 起点事实缺少有效来源：{fact.fact}")
        return person, facts
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(sources)))) as pool:
        opening_people = dict(pool.map(extract_person, sources))
    state.opening_evidence = {p: [f.model_dump() for f in facts] for p, facts in opening_people.items()}
    approval = ask(client, "逐条检查来源能否支持事实及其本人起点可知性。拒收须指出人物、具体事实及依据。",
                   {"sources": sources, "facts": state.opening_evidence}, Gate, label="起点知情核准")
    if not approval.valid:
        raise ValueError(approval.reason)
    state.subjective = {p: {"person_id": p, "name": repo["roles"][p]["role_name"], "known_at_start": [f.fact for f in facts],
                            "current": None, "history": []} for p, facts in opening_people.items()}
    # 初始主观：逐人并行
    def starting_mind(person):
        me = state.subjective[person]
        facts = dict(enumerate(me["known_at_start"], 1))
        if not facts:
            return {key: [] for key in (*OpeningFocus.model_fields, "corrects")}
        focus = ask(client, "依据本人起点可知事实选择此刻最在意的需要、感受、打算、信念和问题。"
                    "只选明确支持各栏的本人事实序号，已有约定才列入承诺。没有则填空数组。新选择留到行动时。",
                    {"name": me["name"], "facts": facts}, OpeningFocus, label=f"人物初始化·初始主观·{me['name']}")
        mind = {"corrects": []}
        for field, refs in focus.model_dump().items():
            if set(refs) - facts.keys():
                raise ValueError(f"{person} 起点{field}引用了不存在的本人事实")
            mind[field] = [facts[i] for i in dict.fromkeys(refs)]
        return mind
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(sources)))) as pool:
        minds = dict(zip(sources, pool.map(starting_mind, sources)))
    for p, mind in minds.items():
        state.subjective[p]["current"] = mind


def assets(repo):
    return {key: repo[key] for key in ("worlds", "objects", "locations", "roles")}


def view_evidence(plan, state, repo):
    """在世界侧绑定来源，人物侧只交付核准正文及本人的历史。"""
    evidence = {}
    for person, facts in plan.views.items():
        body = state.world["characters"].get(person)
        if not body or body["life_status"] in ("dead", "not_born"):
            raise ValueError(f"{person} 无当前行动资格")
        place = body["position"]["location_id"]
        local = {"self": "见该人物 personal", "body": body}
        if place:
            local["here"] = [state.world["locations"][place], repo["locations"][place]]
        available = {}
        for item in facts:
            for key in item.sources:
                if key in local:
                    available[key] = local[key]
                elif key in state.world["objects"]:
                    obj = state.world["objects"][key]
                    where = obj["position"]["location_id"]
                    if place and where and not state.related_places(place, where):
                        raise ValueError(f"{person} 不能从异地物品 {key} 直接取得当前感知")
                    available[key] = repo["objects"][key]
                elif key in state.world["characters"] and key != person:
                    other = state.world["characters"][key]
                    if not state.related_places(place, other["position"]["location_id"]):
                        raise ValueError(f"{person} 不能凭异地人物 {key} 的状态直接观察对方")
                    available[key] = {k: other[k] for k in ("position", "appearance", "clothing")}
                else:
                    raise ValueError(f"{person} 没有可用的感知来源 {key}")
        evidence[person] = available
    return evidence


def _recent(rows):
    # 保留真实停点、原话、送达与世界预测。当前认识在 personal_worlds，历史细节可回读。
    return [dict(group=r["group"], batch=r["batch"], prediction=r["plan"]["prediction"],
                 environment=r["plan"]["environment"], rationale=r["plan"]["rationale"],
                 actual=r["actual"], stops={p:a["stop_before"] for p,a in r["attempts"].items()})
            for r in rows[-3:]]


def schedule(client, repo, group, state, remaining, alternative=None, repairs=1):
    goals = targets(group)
    gid = group["state_before"]["group_id"]
    previous = state.progress.get(gid, {}).get("goals", {})
    status = {key: previous.get(key, {"met": None, "batches": [], "reason": "尚待核实"}) for key in goals}
    material = {"goals": goals, "goal_status": status,
                "open_goals": [key for key, check in status.items() if check["met"] is not True], "objective_state": state.world,
                "assets": assets(repo), "personal_worlds": {p: current(v) for p, v in state.subjective.items()}, "authorized_ongoing": state.ongoing,
                "alternative_world_only": alternative,
                "group_events_world_only": [{k:v for k,v in e.items() if k not in ("todo","required_results")} for e in group["events"]],
                "heard_since_choice": state._waiting_turns,
                "last_batches": _recent(state.history), "remaining_including_this_batch": remaining}
    instruction = ("世界从目标缺口和人物当前处境两端安排本批机会，确保模拟稳定收敛到验收条件。"
                   "heard_since_choice标出听清后尚无新选择回合的人及最近来源[组,批,发言人]，同批选择不算事后回应。结合来言内容与本人顾虑判断是否需要给机会，不预设答复。"
                   "先逐项对照 goals（要求）和 goal_status（当前状态），找出每个未满足目标的具体缺口：它还需要什么实际条件、当前阻碍是什么、上次尝试为什么没达成。"
                   "每个机会必须明确对应一个未满足目标和一个具体阻碍，并说明这个动作怎样直接改变该目标的状态或消除关键阻碍；不能安排与缺口无关的泛泛对话。"
                   "优先安排能直接满足 required_results 的机会；不可行时安排能消除关键阻碍、让下一步能直接满足的机会。剩余批数有限，避免只推进对话而不改变任何目标状态。"
                   "本批只安排凭批前已知信息就能决策的机会。无论同场或异地，仅信息独立且情境允许的尝试可并行；普通交谈逐批接续，争用可以同时尝试。依赖本批新消息或动作的选择必须等实际送达后再调度。不预答同批新问题，不让同一人物同时执行两个新决定。"
                   "比较上次预测、实际结果和人物理解。上次未推进时优先改变真实阻碍，重复尝试要有新条件或继续依据。给人物处理具体分歧的机会，不能安排其必须披露。感知以影响选择的新增事实为先。"
                   "rationale说明各缺口和具体条件如何影响本人选择、竞争响应、绕行成本与反馈判据。先比较直接机会与绕行的新增承诺、移动与回程代价。具备原授权、进度和停点且没有影响决定的新条件时列continuations，否则给新机会。仅有身体/认知事实支持时标记recall_limits。备选路径和失败经验只供本线规划，不能当作本线事实。预测、私密心理和目标留在世界侧。环境措施待执行。需要此前某批的完整记录才请求batches，返回后直接调度。"
                   "反例：某人的 view 只能写『看到甲把某物放到柜台』，不能写『乙内心犹豫』——后者是他人私密心理，绝不能进该人的 view。")
    instruction += ("views 对每人给出 fact 与 sources。只写新增的当前可见事实，已经送达的原话由程序提供，"
                    "无新增感知可给空列表。来源键仅选 self（本人已知和最近体验）、body（本人身体）、"
                    "here（所在场所）、具体物品编号或同地点他人编号（仅外观位置）。"
                    "异地通讯须经实际送达。容器遮挡、未读文字、私有认识均不能当作公开事实。"
                    "优先给已收到问题且可回应的人机会，仍由本人决定。")
    material["history_index"] = [[r["group"], r["batch"]] for r in state.history]
    for attempt in range(1 + repairs):
        plan = ask(client, instruction, material, Scheduling, label="世界调度·缺口分析与安排").root
        records = []
        if isinstance(plan, ReadHistory):
            requested = set(plan.batches)
            records = [r for r in state.history if (r["group"], r["batch"]) in requested]
            plan = ask(client, instruction, {**material, "requested_records": records}, Plan, label="世界调度·缺口分析与安排")
        try:
            if set(plan.continuations) - (plan.views.keys() & state.ongoing.keys()):
                raise ValueError("续行缺少本人原授权或当前安排")
            evidence = view_evidence(plan, state, repo)
        except ValueError as exc:
            if attempt >= repairs:
                raise
            material["prior_rejection"] = {"reason": str(exc), "candidate": plan.model_dump()}
            continue
        plan.recall_limits = {k: v for k, v in plan.recall_limits.items() if k in plan.views}
        if not plan.views and not plan.environment:
            return plan
        gate = ask(client, "仅核对感知、续行与并行的事实、知情、时序和自主边界。跨场景也不得预知回应。"
                   "逐条核对来源是否真的支持感知，注意遮挡、阅览权限、过期事实和他人私密内容。拒收指出具体越界或关键缺证，不以推进慢或另有更优方案拒收。",
                   {"candidate": plan.model_dump(), "before": state.world, "ongoing": state.ongoing,
                    "evidence": evidence, "personal": {p:current(state.subjective[p]) for p in plan.views},
                    "recent": material["last_batches"], "requested": records}, Gate,
                   label="调度·知情与因果核对")
        if gate.valid:
            return plan
        # 审核没过：带上拒收意见，让世界重新思考安排
        material["prior_rejection"] = {"reason": gate.reason, "candidate": plan.model_dump()}
    raise ValueError(f"调度未通过：{gate.reason}")


def resolve(client, repo, state, plan, actions, revision=None):
    outcome = ask(client, "裁定本批实际经过。若 revision 非空，仅纠正所指违规及其直接影响，保留其余合法结果。每项后果须来自已授权尝试和现实条件，止于人物停点。"
                  "summary保留真正发生的动作，不另写对白。listeners 按本人 utterances 从头逐句记录实际说出的句子，每句填听清者编号列表，未说出的尾句直接省略。"
                  "异地或位置未知的听者须在 delivery_basis 写明传声途径与实际依据；observations 只写本人实际感知的动作、声音或听不全的片段，不复述程序将交付的原话。"
                  "每项观察对应实际执行人，异地观察也要在对应执行的delivery_basis说明传递途径。环境观察只限本批已实施措施所在地点。"
                  "新增个人保管人必须本人已选择take_custody并实际取得，在该人的received将物品绑定其选项序号。接收意向或尚未接触不改变保管人。"
                  "物品取出或移交时核对保管人、位置、容器及受影响的内容物，移出原容器时更新 container_id，所有权不自动转移。"
                  "共同时间只推进一次；executions逐人记录本批实际动作、听者、耗时与止步处。已授权但只完成一部分填ongoing；停止或条件变化需重选填stopped。changes只写实际状态变化，fields只写变化字段，关系identity为三元组。"
                  "反例：不能把『甲说完要求，乙当场回答』写成同一条 execution——乙的回答需要乙本人在本批有独立回合，否则甲的执行只能止于说完，status 填 stopped。未发生的不能写成已发生，段末才出现的回应不能倒灌到段首。"
                  "本批产生的新信息需要另一人物回答或重新决策时，该人物本批不得回应，裁定停在其动作完成处，回应留到下一批；未受此类变化影响的常规过程可连续结算。",
                  {"before": state.world, "assets": assets(repo), "revision": revision, "environment_attempt": plan.environment,
                   "views": {p: [f.fact for f in facts] for p, facts in plan.views.items()}, "attempts": actions, "prior_progress": {p: state.ongoing[p] for p in plan.continuations}}, Outcome, label="世界裁定·因果")
    try:
        return _execution_result(state, actions, outcome, plan.environment)
    except ValueError as exc:
        raise InvalidExecution(str(exc), outcome.model_dump(mode="json")) from exc


class InvalidExecution(ValueError):
    def __init__(self, reason, candidate):
        super().__init__(reason)
        self.candidate = candidate


def _observations(state, outcome, environment):
    bodies = state.world["characters"]
    for listener, notes in outcome.observations.items():
        if not notes:
            continue
        dest = bodies[listener]["position"]["location_id"]
        origins = outcome.observation_sources.get(listener)
        if origins is None and len(outcome.executions) == 1:
            origins = [next(iter(outcome.executions))] * len(notes)
        if not origins or len(origins) != len(notes):
            raise ValueError(f"{listener} 的观察须逐条绑定来源")
        for origin in origins:
            if origin.startswith("environment/"):
                place = origin.split("/", 1)[1]
                if environment and state.related_places(place, dest):
                    continue
                raise ValueError(f"{listener} 环境观察无本地措施依据")
            if origin not in outcome.executions:
                raise ValueError(f"{listener} 观察来源 {origin} 未执行")
            source = bodies[origin]["position"]["location_id"]
            if origin != listener and not state.related_places(source, dest):
                if not outcome.executions[origin].delivery_basis.get(listener, "").strip():
                    raise ValueError(f"{origin} 到 {listener} 的观察缺少实际传递依据")


def _custody(state, actions, outcome, after):
    # 仅核实新增个人保管。组织、既有保管人及所有权另按状态规则处理。
    expected = set()
    for change in outcome.changes:
        if change.section != "objects" or "custodian_ids" not in change.fields:
            continue
        item = change.identity
        old = state.world["objects"][item]["custodian_ids"] or []
        new = after["objects"][item]["custodian_ids"] or []
        expected.update((p, item) for p in set(new) - set(old) if p in state.subjective)
    for person, execution in outcome.executions.items():
        choices = actions[person].get("take_custody", [])
        held = [item for actor, item in expected if person == actor]
        if len(choices) == len(held) == 1 and not execution.received:
            # 唯一映射由程序装配。物品语义是否相同仍由联合判断核实。
            execution.received[held[0]] = 1
        if len(set(execution.received.values())) != len(execution.received):
            raise ValueError(f"{person} 不能用一个保管选择接收多件物品")
        for item, index in execution.received.items():
            if (person, item) not in expected or not 1 <= index <= len(choices):
                raise ValueError(f"{person} 接管 {item} 缺少对应的本人保管选择或状态变化")
            expected.remove((person, item))
    if expected:
        raise ValueError(f"新增保管人缺少本人接收执行依据 {sorted(expected)}")


def _execution_result(state, actions, outcome, environment=None):
    if outcome.executions.keys() != actions.keys():
        raise ValueError("执行记录必须逐一对应已授权行动")
    if any(p not in state.subjective or state.world["characters"][p]["life_status"] in ("dead","not_born") for p in outcome.observations):
        raise ValueError("体验接收人不存在")
    for person, execution in outcome.executions.items():
        lines = actions[person]["utterances"]
        count = len(execution.listeners)
        if count > len(lines) or (execution.status == "finished" and count != len(lines)):
            raise ValueError(f"{person} 实际发言与授权句数不符")
        for people in execution.listeners:
            for listener in people:
                target = state.world["characters"].get(listener)
                if not target or target["life_status"] in ("dead", "not_born"):
                    raise ValueError(f"无效听者 {listener}")
                source = state.world["characters"][person]["position"]["location_id"]
                dest = target["position"]["location_id"]
                if not state.related_places(source, dest) and not execution.delivery_basis.get(listener, "").strip():
                    raise ValueError(f"{person} 到 {listener} 缺少实际传声依据")
        if execution.seconds > outcome.elapsed_seconds:
            raise ValueError(f"{person} 执行耗时超过共同时间窗")
        if execution.status == "ongoing" and not actions[person].get("may_continue"):
            raise ValueError(f"{person} 未授权续行")
    _observations(state, outcome, environment)
    after = state.resulting_world(outcome.changes)
    _custody(state, actions, outcome, after)
    after["story_seconds"] += outcome.elapsed_seconds
    return outcome, after


def _state_support(goals, records, before, after):
    """逐字段回放到最后一次有效变化。0 只代表本线入口已满足的值。"""
    entry = records[0].get("entry_state", before)
    def read(world, section, identity):
        if section == "relationships":
            return next((r for r in world[section] if tuple(r[k] for k in REL) == identity), None)
        return world[section].get(identity)

    support = {}
    for table, (_, prefix, identifier, _) in KINDS.items():
        section = table if identifier else "relationships"
        for key, target in goals.items():
            if not key.startswith(prefix + "/"):
                continue
            identity = target[identifier] if identifier else tuple(target[k] for k in REL)
            final = read(after, section, identity)
            required = target["after_values"]
            removed = target.get("operation") == "remove"
            if (removed and final is not None) or (not removed and
                    (final is None or any(final[k] != value for k, value in required.items()))):
                support[key] = None
                continue
            initial = read(entry, section, identity)
            current = dict(initial) if initial is not None else None
            origins = dict.fromkeys(required, 0)
            existence = 0
            for row in records:
                for change in row["actual"].get("changes", []):
                    if change["section"] != section:
                        continue
                    who = change["identity"]
                    if (tuple(who) if isinstance(who, list) else who) != identity:
                        continue
                    if change["operation"] == "remove":
                        current, existence = None, row["batch"]
                        continue
                    if current is None:
                        current, existence = {}, row["batch"]
                    for field, value in change["fields"].items():
                        if field in required and (field not in current or current[field] != value):
                            origins[field] = row["batch"]
                        current[field] = value
            if removed:
                proof = [existence] if current is None else []
            elif current is None or any(k not in current or current[k] != v for k,v in required.items()):
                proof = []
            else:
                proof = sorted(set(origins.values()) - {0}) or [existence]
            support[key] = proof
    return support


def assess(client, goals, group_history, row, before, after, *, assets_used=None, repairs=0):
    records = group_history + [row]
    support = _state_support(goals, records, before, after)
    facts = {r["batch"]: r["actual"] for r in records}
    # 交付完整后态，前态只发有变化的实体。其余字段沿用后态，不重复整本资料。
    prior = {"story_seconds": before["story_seconds"]}
    for section in ("characters", "objects", "locations"):
        prior[section] = {k:v for k,v in before[section].items() if after[section].get(k) != v}
    if before["relationships"] != after["relationships"]:
        prior["relationships"] = before["relationships"]
    verdict = ask(client, "核对实际后果与共享时间、接收范围和本人授权。越过停点、虚构未授权的动作或发言、用本批信息替人物回答须拒收。核对听者所处地点、遮挡和真实通讯途径，物品位置与实际交接须一致。逐人检查新认识前提是否限于本人先前认识及其收到的信息；允许误解。若反证指向客观后果填fault=objective；个人更新越界填personal并列affected_people及personal_fields中对应的本人字段名；判断自身缺证填judgment。"
                  "after是完整候选后态，before仅列相异实体的完整前态，没列出的与after相同。"
                  "逐项核对事件结果，引用实际动作、原话与接收经过，reason定位具体依据或阻碍。计划不作证。缺证填null，尚未实现填false。"
                  "state_support由程序回放显式状态，null表示不符，空数组缺证，0表示入口已有。成立时可留空batches由程序绑定批号，仍须核实变化有真实行为支持。"
                  "接管须核实received对应本人take_custody的同一物品及已执行的接收，不能只因状态已改就通过。合法未达标照常提交。",
                  {"goals": goals, "state_support": support, "actual_by_batch": facts, "current_batch": row["batch"],
                   "participant_experience": row.get("participant_experience", {}),
                   "choice_authorizations": row.get("attempts", {}),
                   "before": prior, "after": after, "sources": assets_used}, Verdict, label="目标验收")
    if not verdict.valid:
        raise ValueError(f"{verdict.fault}：{verdict.reason}")
    missing = goals.keys() - verdict.goals.keys()
    if missing and repairs:
        supplement = ask(client, "仅补齐遗漏目标，按本组实际批号和当前后态判断。缺证填null。",
                         {"goals": {k: goals[k] for k in sorted(missing)}, "actual_by_batch": facts,
                          "after": after, "state_support": support}, Verdict, label="补充遗漏目标")
        if not supplement.valid:
            raise ValueError(supplement.reason)
        verdict.goals.update({k:v for k,v in supplement.goals.items() if k in missing})
    findings = {}
    for key in goals:
        finding = verdict.goals.get(key, Finding(met=None, batches=[], reason="验收未覆盖"))
        cited = set(finding.batches)
        if finding.met:
            if key in support:
                proof = support[key]
                if proof is None:
                    finding = Finding(met=False, batches=[], reason="实际后态与显式目标不一致")
                elif proof and not cited:
                    finding.batches = proof
                elif not proof or cited != set(proof):
                    finding = Finding(met=None, batches=[], reason=f"未准确引用实际状态变化，程序回放批次 {proof}")
            elif not cited or any(b not in facts or not any(facts[b].get(field) for field in
                    ("executions", "observations", "changes", "summary")) for b in cited):
                finding = Finding(met=None, batches=[], reason="达标证据缺少本组有效经过")
        findings[key] = finding
    verdict.goals = findings
    return verdict
