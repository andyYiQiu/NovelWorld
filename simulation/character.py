import json
from model.ModelClient import ask
from simulation.contracts import Action, Choice, Perspective, Recall, Recalled


def current(personal):
    return {k: v for k, v in personal.items() if k != 'history'}


def act(client, personal, view, limit, body):
    context = {"personal_world": current(personal), "current_perception": view}
    instruction = ("你扮演此人。结合需要、情绪、信念、目标和意图决定行动，可拒绝、等待或误判。"
                   "你有自己的本职工作和职责，应主动推进，而不是一味被动等待别人回应；只有在确需等待某人的回应才能继续时才等待。"
                   "遇到新信息或他人自主选择就停。只有已决定且可持续执行的动作才授权续行。"
                   "反例：你只能说『我听到A说……』或『我看到某物……』，不能说『B心里怎么想』——你不知道他人的私密心理；把推测写成事实就是知情越界。")
    choice = ask(client, instruction + "确需回想时先给具体检索词，否则直接交付行动。", context, Choice, label=f"人物行动·{personal['name']}").root
    trace = None
    if isinstance(choice, Recall):
        hits = []
        for record in personal["history"]:
            # Search only this person's original committed episode, never nested recall transcripts.
            episode = {k: v for k, v in record.items() if k != "recall"}
            text = json.dumps(episode, ensure_ascii=False).casefold()
            score = sum(term.casefold() in text for term in set(choice.keywords))
            if score:
                hits.append((score, episode))
        hits.reverse()
        hits.sort(key=lambda hit: hit[0], reverse=True)
        original = [episode for _, episode in hits[:5]]
        # Include later corrections to selected records, in chronological order.
        pinned = {(r["group"], r["batch"]) for r in original}
        for r in personal["history"]:
            identity = (r["group"], r["batch"])
            if identity not in pinned and any(tuple(key) in pinned for key in r["interpretation"].get("corrects", [])):
                original.append({k: v for k, v in r.items() if k != "recall"})
                pinned.add(identity)
        received = original
        if original and limit:
            evidence = {"original": original, "objective_condition": body, "effect_basis": limit}
            received = ask(client, "只根据当前有据的提取作用形成本人能回想的片段；可保留、遮蔽或有据偏差。",
                           evidence, Recalled, label=f"人物回想·{personal['name']}").accessible
        trace = dict(query=choice.keywords, originals=original, delivered=received, processing_basis=limit)
        choice = ask(client, instruction, {**context, "recall": received}, Action, label=f"人物行动·{personal['name']}")
    return choice.model_dump(), trace


def interpret(client, personal, experience, revision=None):
    update = ask(client, "以本人身份解释刚经历的事。区分听到、理解、相信、同意和履约；保留有效事项，"
                 "更新需要与紧迫感、情绪、信念、目标和意图。允许有据误解。反例：上一批许下的承诺或未解的顾虑不能凭空消失——未履行就保留在 commitments 或 questions 里，或根据新的感知说明它为什么不再是当前重点；出现了新的、更紧迫的本职工作或任务时，把它纳入当前需要，而不是只停留在旧顾虑上。",
                 {"personal_world_before": current(personal), "experience": experience,
                  **({"revise_own_candidate": revision} if revision is not None else {})}, Perspective, label=f"人物主观更新·{personal['name']}").model_dump()
    owned = {(r["group"], r["batch"]) for r in personal["history"]}
    update["corrects"] = [k for k in update["corrects"] if tuple(k) in owned]
    return update
