"""长材料的阅读和定位。页只安排传输，不规定作品的章节、篇幅或视角。"""
import json
from pydantic import Field
from inputs.state_fields import StrictRecord, Text
from model.ModelClient import ask


# 按序列化字符估算调用规模，单个不可分的写作单元或显式回读不截断。
NOTES = "分段阅读索引（仅用于定位，写作须回读原文）"
MATERIAL_PAGE = 56_000
TEXT_PAGE = 16_000


def size(data):
    return len(json.dumps(data, ensure_ascii=False))


class Reading(StrictRecord):
    notes: Text = Field(description="按组和批次标明值得回看的选择、关系变化、细节、歧义及关联。仅供选材")


class ReadMore(StrictRecord):
    parts: list[int] = Field(default_factory=list)
    batches: dict[str, list[int]] = Field(default_factory=dict)


def reading_pages(drafts, entries):
    page, used = {}, 0
    for gid, rows in drafts.items():
        opening = size(entries[gid])
        for row in rows:
            weight = size(row)
            if page and used + weight + (0 if gid in page else opening) > MATERIAL_PAGE:
                yield page
                page, used = {}, 0
            if gid not in page:
                used += opening
            page.setdefault(gid, []).append(row)
            used += weight
    if page:
        yield page


def overview(client, context, entries, drafts, boundary):
    pages = list(reading_pages(drafts, entries))
    if len(pages) == 1:
        return {"setting":context, "entry_states":entries, "frozen_drafts":drafts}
    notes = []
    for i, page in enumerate(pages, 1):
        locations = {g:[row["batch"] for row in rows] for g,rows in page.items()}
        reading = ask(client, "作家分段阅读冻结原文。找出有哪些选材可能、哪里须回读，保留相反解释。"
                      "简记定位线索，不编剧情，不替全篇定结构。" + boundary,
                      {"设定":context, "本线入口":{g:entries[g] for g in page},"实际素材":page},
                      Reading, label=f"作家阅读 {i}/{len(pages)}")
        notes.append({"范围":locations,"阅读笔记":reading.notes})
    return {"setting":context, NOTES:notes}


def section_pages(parts, chapter_groups, drafts, entries):
    """连续覆盖初稿，重复来源只算一次。单章不在中间截断。"""
    weights = {g:size(entries[g])+size(rows) for g,rows in drafts.items()}
    start, groups, used, text = 0, set(), 0, 0
    for i, (part, needed) in enumerate(zip(parts, chapter_groups, strict=True)):
        cost = sum(weights[g] for g in needed - groups)
        if i > start and (used + cost > MATERIAL_PAGE or text + len(part) > TEXT_PAGE):
            yield start, i, groups
            start, groups, used, text = i, set(), 0, 0
            cost = sum(weights[g] for g in needed)
        groups.update(needed)
        used += cost
        text += len(part)
    yield start, len(parts), groups


def locate(request, drafts, written):
    if any(not 1 <= i <= written for i in request.parts):
        raise ValueError("回读仅限已写的部分")
    found = {}
    for gid, numbers in request.batches.items():
        if gid not in drafts or not numbers or set(numbers) - {row["batch"] for row in drafts[gid]}:
            raise ValueError("回读请求未指向本线实际批次")
        found[gid] = [r for r in drafts[gid] if r["batch"] in numbers]
    if not found and not request.parts:
        raise ValueError("回读请求为空")
    return found


def reader_entry(text, rows):
    """用成文原文和确实出现的原句定位，保留组、批次和发言归属。"""
    lines = []
    for (group, batch), row in rows.items():
        for speaker, action in row.get("executions", {}).items():
            for i, phrase in enumerate(action.get("utterances", []), 1):
                if phrase and phrase in text:
                    lines.append([group, batch, speaker, i, phrase])
    result = {"原文": text if len(text) <= 120 else text[:60] + " […] " + text[-60:]}
    if lines:
        result["成文中出现的原句"] = lines
    return result


def write_part(client, instruction, material, parts, drafts, entries, context, groups):
    def send():
        prompt = instruction + "\n" + json.dumps(material, ensure_ascii=False)
        return client.chat([{"role":"user","content":prompt}]).strip()
    original = instruction
    instruction += ('若本次确需补读，可先单独返回 READ 后跟 JSON，如 READ {"parts":[1],"batches":{"G001":[2]}}。'
                    '只选本书已有编号，两个字段均可省略其一。回读一次后直接写正文。')
    text = send()
    if text.startswith("READ {"):
        request = ReadMore.model_validate_json(text[5:], strict=True)
        extra = locate(request, drafts, len(parts))
        material["已写前文"].update({i:parts[i-1] for i in request.parts})
        if extra:
            material["补读原文"] = extra
            material["补读入口"] = {g:entries[g] for g in extra}
            material["设定"] = context
            groups.update(extra)
        instruction = original + "已补读。现在只交付正文。"
        text = send()
        if text.startswith("READ {"):
            raise ValueError("已补读，仍未交付正文")
    return text
