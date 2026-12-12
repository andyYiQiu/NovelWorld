import json
import re
from time import perf_counter
from model.ModelClient import ask
from simulation.contracts import Outline


def _glossary(assets):
    """编号 → 自然名称 的词汇表（地点/物品/人物）。"""
    result = {}
    for key, name_key in (("locations", "location_name"), ("objects", "object_name"), ("roles", "role_name")):
        items = assets.get(key, {}) if assets else {}
        if not isinstance(items, dict):
            continue
        for code, item in items.items():
            name = item.get(name_key)
            if name:
                result[code] = name
                for alias in item.get("aliases", []) or []:
                    if alias:
                        result[alias] = name
    return result


def _setting(assets):
    """场景素材：地点/物品的完整描述（名称、外观、用途、设施、布局、可达性、可见性）。"""
    result = {}
    for key, fields in (("locations", ("location_name", "description", "facilities", "spatial_layout", "access_routes", "visibility_conditions")),
                        ("objects", ("object_name", "description", "function"))):
        items = assets.get(key, {}) if assets else {}
        if not isinstance(items, dict):
            continue
        for code, item in items.items():
            desc = {f: item.get(f) for f in fields if item.get(f)}
            if desc:
                result[code] = desc
    return result


def _characters(assets):
    """人物设定：姓名、性别、昵称、性格、背景。"""
    result = {}
    roles = assets.get("roles", {}) if assets else {}
    if not isinstance(roles, dict):
        return result
    for code, item in roles.items():
        desc = {f: item.get(f) for f in ("role_name", "gender", "nickname", "personality", "profile") if item.get(f)}
        if desc:
            result[code] = desc
    return result


STYLE_PRESETS = {
    "冷峻": "文风冷峻克制：像冰山下埋着情绪，多用留白、静默和细节，不铺陈情感，让克制本身成为力量。",
    "温润": "文风温润：多写人物的内心温度和情感波动，用草稿里的『人物心理』（情绪、需要）写出人物的柔软、挣扎和牵挂，让读者感受到人的温度。",
    "极简": "文风极简：像海明威或卡佛，少形容词，多用动作、细节和留白说话，克制到留出想象空间。",
    "口语": "对话口语化：人物说话要像真人、符合身份和处境，不要书面腔、不要朗读腔。",
    "浓烈": "文风浓烈：写足人物的情绪起伏、内心冲突和关系张力，把冲突和情感都推到台面上。",
}


def _translate(text, glossary):
    """把文本里的内部编号替换成自然名称（从源头消除编号）。"""
    for code in sorted(glossary, key=len, reverse=True):
        name = glossary[code]
        text = text.replace(code + name, name)  # 去掉"编号+名称"连写导致的重复
        text = text.replace(code, name)
    return text


def _quality_report(story, glossary, drafts=None):
    """程序侧机械质检：检测编号残留、重复段落、疑似陌生姓名，报告是否归零。"""
    from collections import Counter
    ids = sorted(set(re.findall(r'(?<![A-Za-z])[OLPGE][0-9]{3}(?![0-9])', story)))
    paras = [p.strip() for p in story.split('\n') if len(p.strip()) >= 10]
    dups = [p[:18] for p, c in Counter(paras).items() if c >= 3]
    roster = [glossary[k] for k in sorted(glossary) if re.fullmatch(r'P[0-9]{3}', k)]
    unknown = []
    try:
        import jieba.posseg as pseg
        legal = set(roster)
        if drafts:  # 草稿里出现的名字（含死者、提及者）也算合法
            draft_text = _translate(json.dumps(drafts, ensure_ascii=False), glossary)
            legal |= {w.word for w in pseg.cut(draft_text) if w.flag == 'nr' and 2 <= len(w.word) <= 4}
        surnames = {n[0] for n in roster}
        suffixes = {'姐', '哥', '姨', '叔', '伯', '婶', '嫂', '弟', '妹', '爷', '奶', '师', '总', '老'}
        found = {w.word for w in pseg.cut(story)
                 if w.flag == 'nr' and 2 <= len(w.word) <= 3 and w.word[0] in surnames
                 and w.word not in legal and not (len(w.word) == 2 and w.word[1] in suffixes)
                 and not any(w.word.startswith(n) and w.word != n for n in roster)}
        unknown = sorted(found)
        # 疑似错别字：与名单里某人仅一字之差（如"雷庆"误作"罗庆"），漏网于姓氏过滤
        near_miss = {w.word for w in pseg.cut(story) if w.flag == 'nr' and 2 <= len(w.word) <= 3
                     and w.word not in legal
                     and any(len(w.word) == len(n) and sum(a != b for a, b in zip(w.word, n)) == 1
                             for n in roster)}
        unknown = sorted(set(unknown) | near_miss)
    except Exception:
        pass
    print(f"[质检] 编号残留：{'✓ 无' if not ids else ids}", flush=True)
    print(f"[质检] 重复段落：{'✓ 无' if not dups else dups}", flush=True)
    print(f"[质检] 疑似陌生姓名：{'✓ 无' if not unknown else unknown}", flush=True)
    print(f"[质检] 人物名单（请人工核对）：{'、'.join(roster)}", flush=True)
    return not ids and not dups and not unknown


def _trim(row):
    """裁剪批次记录到叙述所需：经过、感知、状态变化、人物的决策理解与行动后心理。"""
    pp = row.get("personal_perspectives") or {}
    return {
        "batch": row.get("batch"),
        "time_window": row.get("time_window"),
        "summary": row.get("summary"),
        "executions": row.get("executions"),
        "observations": row.get("observations"),
        "changes": row.get("changes"),
        "人物心理": {p: {
            "决策理解": v.get("decision_understanding"),
            "行动后心理": v.get("interpreted_after"),
        } for p, v in pp.items()},
    }


def _chapter_material(drafts, chapter):
    """按章节的批次取舍构建素材：focus 的批次给裁剪后的全量，其余给一句话摘要。"""
    result = {}
    for gid in chapter.source_groups:
        rows = drafts.get(gid, [])
        focus = set(chapter.focus_batches.get(gid, []))
        if not focus and rows:  # 没标注时默认聚焦最后一批（通常是收束）
            focus = {rows[-1].get("batch")}
        expanded, summarized = [], []
        for row in rows:
            if row.get("batch") in focus:
                expanded.append(_trim(row))
            else:
                summarized.append({"batch": row.get("batch"), "summary": row.get("summary", "")})
        result[gid] = {"详写": expanded, "概括": summarized}
    return result


def narrate(client, drafts, writing_request="", assets=None, target_length=5000, relationships=None, style=None):
    glossary = _glossary(assets)
    setting = _setting(assets)
    background = (assets or {}).get("worlds")
    characters = _characters(assets)
    style_rule = STYLE_PRESETS.get(style, "") if style else ""
    if style_rule:
        style_rule += "文风只改笔调和修辞、不新增任何事实；情绪、心理、环境、动作、物件、事件细节都必须有据，来自草稿的人物心理和实际经过，不凭空添加。"
    name_rule = ("表面质量要求：人物姓名、地点名称、物品名称必须与草稿完全一致，不得改写、缩写、同音替代或编造；"
                 "不得出现错别字；语句通顺、标点规范、没有病句。")
    quality_rule = ("深层质量要求（必须严格满足，否则就是只交代发生了什么、不是小说）："
                    "核心：先确定要让读者经历什么——一个人怎样理解、怎样选择、又因此失去或得到什么；判断一种写法，不看它是否符合某条技巧，而看它在这篇作品里实际产生了什么。"
                    "故事重心：放在人物之间『还要怎样共同生活』上——他们未了的关系、日常的往来牵连，以及事情发生后这些关系承受的影响；不要只写事情的过程和结果，要让人物关系和生活成为前台。"
                    "可选手段（用哪种看它产生了什么，不是每篇都必须遵守）：①写每场戏前先问人物此刻想得到什么、最怕被问什么、愿意做到哪一步；②每场戏开头结尾要有变化（知道的事、关系、机会、风险），没变化就压缩或合并；③用有代价的选择塑造人物，问一句他为什么不能轻松做这个决定；④让对话成为行动（求助、试探、掩饰、挽留），不是介绍背景，更不要复述已知信息；⑤细节帮读者理解生活、关系、情绪或后续，不是罗列；⑥安排信息：先让读者知道关心什么再保留答案，分清人物相信的、叙述者知道的、故事证实的；⑦节奏：意外、发现、关系变化、艰难选择给篇幅，重复劳动和读者已明白的概述或略过；⑧动作和心理互补不重复解释；⑨结尾可以不解决外部问题，但人物要知道了某件事、失去了某种可能、或做了个有限决定。"
                    "四条硬性提醒（必须避免）：㈠不要让人物照念事实或复述已知信息，让人物说人话（有承认、保留、回避），最有生命的时刻往往发生在人物停止复述的时候；㈡人物行为要有可信动机，叙述要如实交代谁做了什么、谁停顿、谁结束，人物呈现和叙述评价要一致；㈢重要结论要有形成过程，前文强调不确定，后文就不能突然断言，要么补足过程、要么调低结论强度；㈣结尾落在人物和关系上，不要又缩回到事情的过程说明里。"
                    "写完自查：人物真正想要什么？什么让他不能轻易得到？他做了什么、带来什么后果？哪些内容读者已明白却还在重复解释？前后是否一致（时间、地点、人物在场、信息获得顺序）？")
    # 作家是润色加工者：草稿是素材，不是逐字来源。
    plan = ask(client, "你是资深小说作家。冻结草稿只是素材，不是逐字来源；你要像资深作家一样判别：哪些是值得写的关键事件，哪些是垃圾草稿内容。"
               "先识别全书的几个关键事件（例如：一次关键说明、一次追问、一次关键动作、一次关键交代），每个关键事件正文只写一次。"
               "草稿里同一事件反复出现的那几批是冗余垃圾，只保留最能代表该事件的 1 批，其余直接略去，不要为同一事件的每次出现单独设章。"
               "关键转折、人物冲突、关键选择、必要对话与因果保留并展开；常规经过、背景铺垫简洁概括；与主线无关的琐碎、反复出现的等待与重复经过直接略去。"
               "用 theme 写全书立意——不是一句话标签，而是写清：主题句 + 通过哪些情节、人物选择、意象来展现 + 结尾留白或反讽、不把结论说死。"
               "用 structure 写叙事设计——写清：张力曲线（冲突如何逐步升级、哪里有转折与悬念、哪里放缓）+ 信息揭示节奏（读者何时知道什么、制造什么悬念）+ 倒叙或顺叙。"
               f"全书约 {target_length} 字，不要写成长篇，据此自行决定章节数和每章篇幅。"
               "分章时一个关键事件一章（或紧密相关的几个合章），不要一个事件拆成很多章，也不要一章里堆多个重复事件。"
               "每章用 source_groups 标注来源组，用 focus_batches 标注本章要详写的批次号——每个关键事件只标它的 1 个代表批次，其余批次一律略去。"
               "每章用 purpose 写清本章创作设计：目的、视角（跟随谁、全知或限知）、详略取舍、信息揭示次序、伏笔呼应，并写明本章制造什么冲突或悬念、读者读完本章后的感受或疑问；summary 写内容概要。" + name_rule + quality_rule + style_rule,
               {"writing_request": writing_request, "frozen_drafts": _translate(json.dumps(drafts, ensure_ascii=False), glossary), "词汇表": glossary, "世界背景": background, "人物设定": characters, "人物关系": relationships, "场景素材": setting},
               Outline, reasoning_effort="high", label="叙述规划·章节构思")
    parts = []
    per_chapter = max(400, target_length // max(1, len(plan.chapters)))
    for chapter in plan.chapters:
        chapter.source_groups = [g for g in chapter.source_groups if g in drafts]
    for chapter in plan.chapters:
        material = _translate(json.dumps({"世界背景": background, "人物设定": characters, "人物关系": relationships, "场景素材": setting, "草稿素材": _chapter_material(drafts, chapter)}, ensure_ascii=False), glossary)
        prompt = ("你是小说作家，负责把草稿加工、组织、升华成小说正文，不是把草稿逐批翻译出来。"
                  "本章的创作设计（purpose）已经给定，必须严格按它执行：达到本章目的、用指定视角、按详略取舍、按信息揭示次序、埋下指定伏笔。"
                  "素材里「详写」的批次是关键转折、必要对话和选择，展开描写、写出人物弧光；其中的『人物心理』（行动后心理：情绪、信念、需要、目标、意图）是心理描写的依据，用它写人物的内心，不要凭空编造情绪；「场景素材」里的地点、物品描述（含可见性、可达性）是环境与知情边界的依据，用它写场景的外观、布局、氛围，并按可见性、可达性保证谁看得见谁、谁听得到谁，不要凭空编造环境细节；「世界背景」交代时代、社会、生计与规则，是时代与处境描写的依据，用它交代故事的时代背景与社会处境，不要凭空编造；「人物设定」给人物性格与背景，「人物关系」给人物之间的关系与互动模式（如谁在谁面前避开什么话题），是人物描写的依据，用它写人物的性格、动机、关系动态，不要凭空编造；所有素材都是依据，要融入人物的行为、对话、内心和环境的点染里，不要整段照抄罗列；「概括」的批次只是背景，用一句话带过或融入前后文，不要展开，更不要逐批重述。" + quality_rule + style_rule +
                  "语言、节奏、视角和顺序可以重新设计，但不得新增草稿里没有的动作、言语含义、感知、动机、承诺、环境条件或因果；"
                  "人物当时知道什么与读者何时获知分别约束，不把段末所知回填到段首，不让其他人物提前知道。" + name_rule +
                  f"本章正文约 {per_chapter} 字，不要明显超出。"
                  "只交付正文，不要输出章节标题或任何 markdown 标题（不要 # 或 ##），直接开始正文。\n" + material
                  + "\n创作要求：" + writing_request
                  + "\n全书立意与结构：" + _translate(json.dumps({"theme": plan.theme, "structure": plan.structure}, ensure_ascii=False), glossary)
                  + "\n本章安排：" + _translate(chapter.model_dump_json(), glossary)
                  + "\n已发表前文：" + "\n\n".join(parts))
        t0 = perf_counter()
        print(f"▶ 正文写作·{chapter.title}", flush=True)
        text = client.chat([{"role": "user", "content": prompt}], reasoning_effort="high")
        print(f"✓ 正文写作·{chapter.title}（{perf_counter() - t0:.0f} 秒）", flush=True)
        if not isinstance(text, str) or not text.strip():
            continue
        text = re.sub(r'^\s*(?:#{1,6}\s*.*(?:\n|$))+', '', text.strip())
        lines = text.split("\n")
        while lines and lines[0].strip() == chapter.title:
            lines.pop(0)
        text = "\n".join(lines).strip()
        if text:
            parts.append(f"## {chapter.title}\n\n{text}")
    story = _translate("\n\n".join(parts), glossary)  # 安全网：剥离残留编号
    _quality_report(story, glossary, drafts)
    return story
