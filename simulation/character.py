import json
from model.ModelClient import ask
from simulation.contracts import Action, Choice, Gate, Perspective, Recall, Recalled


def current(personal):
    result = {k: v for k, v in personal.items() if k != 'history'}
    if personal["history"]:
        last = personal["history"][-1]
        result["last_experience"] = {k: last[k] for k in ("group", "batch", "observations", "heard", "spoken") if k in last}
    return result


def _recall(history, keywords, index):
    """索引只属于该线该人。正文只编码一次，命中相同词时只检查新增经历。"""
    from heapq import nlargest
    from collections import Counter
    documents = index.setdefault("documents", [])
    corrections = index.setdefault("corrections", {})
    terms = index.setdefault("terms", {})
    def episode(i):
        return {k:v for k,v in history[i].items() if k != "recall"}
    for i in range(len(documents), len(history)):
        documents.append(json.dumps(episode(i), ensure_ascii=False).casefold())
        for key in history[i]["interpretation"].get("corrects", []):
            corrections.setdefault(tuple(key), []).append(i)
    hits = []
    for word in {s.casefold() for s in keywords}:
        start, positions = terms.get(word, (0, []))
        positions.extend(i for i in range(start, len(documents)) if word in documents[i])
        if word not in terms and len(terms) >= 64:
            terms.pop(next(iter(terms)))
        terms[word] = len(documents), positions
        hits.append(positions)
    if len(hits) == 1:
        best = hits[0][-5:][::-1]
    else:
        scores = Counter(i for group in hits for i in group)
        best = nlargest(5, scores, key=lambda i:(scores[i], i))
    pinned = set(best)
    pending = list(best)
    while pending:
        item = history[pending.pop()]
        for i in corrections.get((item["group"], item["batch"]), []):
            if i not in pinned:
                pending.append(i)
                pinned.add(i)
    return [episode(i) for i in best + sorted(pinned.difference(best))]


def act(client, personal, view, limit, body, index=None):
    context = {"personal_world": current(personal), "current_perception": view}
    if limit:
        context["personal_world"].pop("last_experience", None)
    instruction = ("你扮演此人。结合需要、情绪、信念、目标和意图决定行动，可拒绝、等待或误判。"
                   "你有自己的本职工作和职责，应主动推进，而不是一味被动等待别人回应；只有在确需等待某人的回应才能继续时才等待。"
                   "先看上次亲历与还没解决的关切，区分对方已经做到哪一步、哪些仍需自己选择。可直接回应，也可保留、拒绝或另作打算。"
                   "一次完成本人无需新反馈就能连贯做完的动作。停在需要新信息或他人自主选择的地方。只有持续动作才授权续行。"
                   "若本人现在决定接管某物，在detail写明接收行为，take_custody只摘取其中的物品称呼。询问、看见、交出或日后再接收不填。"
                   "反例：你只能说『我听到A说……』或『我看到某物……』，不能说『B心里怎么想』——你不知道他人的私密心理；把推测写成事实就是知情越界。")
    instruction += ("last_experience 是上次亲历，未必仍在发生。听清的原话以 heard 为准，个人理解可能有误。"
                    "本次要说的原话按顺序只写入 utterances，每一项是一句可独立说完的话，detail 只写动作。"
                    "只说自己现在能决定的话，不预设答复。含发言的行动不授权跨批重播。")
    choice = ask(client, instruction + "确需回想时先给具体检索词，否则直接交付行动。", context, Choice, label=f"人物行动·{personal['name']}").root
    trace = None
    if isinstance(choice, Recall):
        original = _recall(personal["history"], choice.keywords, index if index is not None else {})
        received = original
        if original and limit:
            evidence = {"original": original, "objective_condition": body, "effect_basis": limit}
            received = ask(client, "只根据当前有据的提取作用形成本人能回想的片段；可保留、遮蔽或有据偏差。",
                           evidence, Recalled, label=f"人物回想·{personal['name']}").accessible
            gate = ask(client, "仅核对回想片段是否符合原始记忆与提取条件，禁止泄露私有原因。",
                       {**evidence, "delivered": received}, Gate, label="回想知情核对")
            if not gate.valid:
                raise ValueError(gate.reason)
        trace = dict(query=choice.keywords, originals=original, delivered=received, processing_basis=limit)
        choice = ask(client, instruction, {**context, "recall": received}, Action, label=f"人物行动·{personal['name']}")
    if any(not item.strip() or item not in choice.detail for item in choice.take_custody):
        raise ValueError("接管物品须出自本人当前行动的原文")
    if choice.utterances:
        choice.may_continue = False
    return choice.model_dump(), trace


def interpret(client, personal, experience, revision=None):
    prior = current(personal)
    prior.pop("last_experience", None)
    update = ask(client, "以本人身份解释刚经历的事。区分听到、理解、相信、同意和履约；保留有效事项，"
                 "更新需要与紧迫感、情绪、信念、目标和意图。允许有据误解。反例：上一批许下的承诺或未解的顾虑不能凭空消失——未履行就保留在 commitments 或 questions 里，或根据新的感知说明它为什么不再是当前重点；出现了新的、更紧迫的本职工作或任务时，把它纳入当前需要，而不是只停留在旧顾虑上。",
                 {"personal_world_before": prior, "experience": experience,
                  **({"revise_own_candidate": revision} if revision is not None else {})}, Perspective, label=f"人物主观更新·{personal['name']}").model_dump()
    owned = {(r["group"], r["batch"]) for r in personal["history"]}
    update["corrects"] = [k for k in update["corrects"] if tuple(k) in owned]
    return update
