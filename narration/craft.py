"""按写作任务选择技法。检索只读本地研读卡，绝不从外部作品取故事材料。"""
import json
from collections import Counter
from math import log

from narration.readings import READINGS, SOURCES


WRITING_MODES = ("baseline", "skills", "skills_rag")

SKILLS = {
    "选材": "哪次选择让人物失去或获得了一种可能？围绕它取舍，会留下什么，又会错过什么？",
    "立意": "若有人物的处境与作品的主要关切相抵触，保留这份矛盾会有什么效果？",
    "结构": "读者先遇见什么，又在何时有机会重新理解它？",
    "人物": "人物想做的、实际做的和别人理解的，哪些差异值得读者看到？",
    "视角": "贴近当时的感受和事后回望，各自能让读者看见什么？",
    "场景": "哪些瞬间值得读者亲历，哪些经过在略写或留白时更有力量？",
    "对话": "哪句原话改变了交谈的走向？用直接引语或转述，读者听见的区别在哪里？",
    "节奏": "句长、断段和反复怎样影响读者停留的时间？",
    "张力": "人物想保全什么，又为此付出了什么？有多少可以留给读者体会？",
    "修订": "若初读时有一处失去兴趣，换一种揭示顺序或保留原状，哪种更合适？",
}

# 只用阶段顺序打破同分，不用未命中的练习填满名额。
PRIORITY = {
    "构思": ("选材", "立意", "结构", "人物", "视角", "张力"),
    "正文": ("场景", "人物", "节奏", "视角", "对话", "张力", "结构"),
    "通读": ("修订", "结构", "节奏", "人物", "视角", "对话", "张力", "场景"),
}
TERMS = {note: set(note.terms.split()) for note in READINGS}
FREQUENCY = Counter(term for terms in TERMS.values() for term in terms)


def _features(rows):
    tags, people = set(), set()
    for index, row in enumerate(rows):
        if index:
            tags.add("多批")
        if any(x.get("utterances") for x in (row.get("executions") or {}).values()):
            tags.add("原话")
        for change in row.get("changes") or []:
            if change.get("section") == "objects":
                tags.add("物品")
            if change.get("section") == "relationships":
                tags.add("关系")
        for person, view in row.get("personal_perspectives", {}).items():
            people.add(person)
            if view.get("recalled"):
                tags.add("回想")
    if len(people) > 1:
        tags.add("多人")
    return tags


def _select(stage, structure, purpose, tags):
    def intent(text):
        import re
        text = text.casefold()
        text = re.sub(r"(?<=[a-z]) +(?=[a-z])", "_", text)
        if re.search(r"(?:把|将).{0,16}(?:说成|当成|解释成|归咎于|美化成)", text):
            text += " 自我辩护"
        return text
    structure, purpose = intent(structure), intent(purpose)
    # 在短小的标注词表上按逆文档频率打分。明示写作意图优先，长草稿反复出现同一项不加权。
    weights = {word: (7 if word in purpose else 3 if word in structure else 1) * log(1 + len(READINGS) / count)
               for word, count in FREQUENCY.items() if word in purpose or word in structure or word in tags}
    best = {}
    for note, terms in TERMS.items():
        if note.skill not in PRIORITY[stage] or (note.skill == "对话" and "原话" not in tags):
            continue
        hits = sorted(terms & weights.keys())
        score = sum(weights[word] for word in hits)
        if score and (note.skill not in best or score > best[note.skill][0]):
            best[note.skill] = (score, note, hits)
    ranked = sorted((s for s in PRIORITY[stage] if s in best), key=lambda s: -best[s][0])[:3]
    return ranked, [best[s] for s in ranked]


class WritingGuide:
    def __init__(self, mode):
        if mode not in WRITING_MODES:
            raise ValueError("无效的 writing_mode")
        self.mode = mode
        self.steps = []

    def material(self, stage, rows, purpose="", *, structure="", manuscript=""):
        if self.mode == "baseline":
            return {}
        tags = _features(rows)
        if manuscript:
            tags.add("通读")
            paragraphs = [p for p in manuscript.splitlines() if p.strip() and not p.startswith("#")]
            if len(set(paragraphs)) < len(paragraphs):
                tags.add("重复")
        skills, matches = _select(stage, structure, purpose, tags)
        if self.mode == "skills":
            matches = []
        elif stage == "通读":
            # 通读时避免重复发送构思和各章已用过的笔记。
            used = {r["label"] for step in self.steps for r in step["readings"]}
            matches = [item for item in matches if item[1].label not in used]
        matches = matches[:2]
        guide = {"写作练习": [SKILLS[key] for key in skills]}
        if matches:
            guide["研读笔记"] = [note.tip for _, note, _ in matches]
        extra = {"可选技法（由作家取舍，可全部舍弃，不作故事依据）": guide} if skills else {}
        self.steps.append({
            "stage": stage, "skills": skills, "signals": sorted(tags),
            "readings": [{"label": n.label, "terms": hits, "source": n.source or "NovelWorld 原创练习", "url": SOURCES.get(n.source)}
                         for _, n, hits in matches],
            "additional_chars": len(json.dumps(extra, ensure_ascii=False)) if extra else 0,
        })
        return extra
