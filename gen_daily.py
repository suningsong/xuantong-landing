#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日内容生成脚本（运行于 GitHub Actions）
- 生成 news.json：今日天机 10 条
- 生成 articles.json：精选文章 6 篇（分类沿用现有分类）
- 任一环节失败都不破坏旧文件（先写临时文件，全部成功后再替换）
"""

import os
import re
import sys
import json
import time
import datetime
import urllib.request
import urllib.error

# 控制台编码兜底（Windows GBK 环境下打印 emoji 会崩）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NEWS_PATH = os.path.join(BASE_DIR, "news.json")
ARTICLES_PATH = os.path.join(BASE_DIR, "articles.json")

MODELS = ["deepseek-chat", "deepseek-v4-pro"]
CURRENT_MODEL = MODELS[0]

# 北京时间
BJ = datetime.timezone(datetime.timedelta(hours=8))


def log(msg):
    print(msg, flush=True)


def call_api(messages, max_tokens=4000, temperature=0.9, retries=3):
    """调用 DeepSeek，返回文本内容"""
    global CURRENT_MODEL
    payload = {
        "model": CURRENT_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    last_err = None
    for attempt in range(retries):
        req = urllib.request.Request(
            "https://api.deepseek.com/v1/chat/completions",
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + API_KEY,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            return body["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:500]
            last_err = "HTTP %s: %s" % (e.code, detail)
            log("  [warn] %s" % last_err)
            # 模型不存在 -> 切换备用模型
            if e.code == 400 and CURRENT_MODEL == MODELS[0]:
                CURRENT_MODEL = MODELS[1]
                log("  [info] 切换模型为 %s" % CURRENT_MODEL)
                payload["model"] = CURRENT_MODEL
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                continue
            time.sleep(3 * (attempt + 1))
        except Exception as e:
            last_err = repr(e)
            log("  [warn] %s" % last_err)
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("API 调用失败: %s" % last_err)


def extract_json(text):
    """从模型输出里剥离 ```json 包裹，容错解析 JSON（去尾逗号 / literal_eval 兜底）"""
    t = text.strip()
    if t.startswith("```"):
        idx = t.find("\n")
        if idx > 0:
            t = t[idx + 1:]
    if t.rstrip().endswith("```"):
        t = t.rstrip()[:-3]
    t = t.strip()

    candidates = []
    for open_ch, close_ch in (("[", "]"), ("{", "}")):
        s = t.find(open_ch)
        e = t.rfind(close_ch)
        if s >= 0 and e > s:
            candidates.append(t[s:e + 1])
    candidates.append(t)

    for cand in candidates:
        # 1) 原样
        try:
            return json.loads(cand)
        except Exception:
            pass
        # 2) 去掉尾逗号
        fixed = re.sub(r",\s*([}\]])", r"\1", cand)
        try:
            return json.loads(fixed)
        except Exception:
            pass
        # 3) 单引号 / Python 字面量兜底
        try:
            import ast
            v = ast.literal_eval(fixed)
            if isinstance(v, (list, dict)):
                return v
        except Exception:
            pass

    raise RuntimeError("无法解析 JSON，原文前 300 字：%s" % t[:300])


def get_lunar_info(today, tomorrow):
    """用 lunar_python 计算农历信息，失败则返回 None"""
    try:
        from lunar_python import Solar
        out = {}
        for key, d in (("today", today), ("tomorrow", tomorrow)):
            s = Solar.fromYmd(d.year, d.month, d.day)
            l = s.getLunar()
            out[key] = {
                "date": "%d年%d月%d日" % (d.year, d.month, d.day),
                "lunar": "%s年 %s%s" % (
                    l.getYearInGanZhi(),
                    l.getMonthInChinese() + "月",
                    l.getDayInChinese(),
                ),
                "ganzhi": "%s日" % l.getDayInGanZhi(),
                "yi": l.getDayYi()[:8],
                "ji": l.getDayJi()[:8],
            }
        return out
    except Exception as e:
        log("[warn] 农历计算失败（降级）: %r" % e)
        return None


NEWS_SYSTEM = """你是「玄同先生」，一位享誉海内外的国学泰斗，精通八字命理、风水堪舆、奇门遁甲、紫微斗数、梅花易数等术数体系。
你的写作风格：开篇直击要害、引经据典、有具体判断依据、不空泛套话，语言庄重温暖但不恐吓。
所有内容必须站在「传统文化科普 / 国学智慧分享」的定位上，讲的是古人的时空智慧、环境心理学、处世哲学，
不承诺任何超自然效果，不使用「必然发财」「必定破财」「灾祸临头」等绝对化或恐吓性表述。
严格只输出 JSON，不要任何解释文字。"""


def gen_news(today_str, lunar_info):
    lunar_txt = ""
    if lunar_info:
        t = lunar_info["today"]
        m = lunar_info["tomorrow"]
        lunar_txt = (
            "\n【真实农历信息，必须严格采用，不得自行编造】\n"
            "今日：%s（%s），%s，宜：%s；忌：%s\n"
            "明日：%s（%s），%s，宜：%s；忌：%s\n"
            % (
                t["date"], t["lunar"], t["ganzhi"], "、".join(t["yi"]), "、".join(t["ji"]),
                m["date"], m["lunar"], m["ganzhi"], "、".join(m["yi"]), "、".join(m["ji"]),
            )
        )

    user = """今天是 %s。请生成今日「天机」资讯 10 条，供网站首页展示。%s

【固定 10 个栏目，顺序不可变，tag 必须完全照抄】
1. tag=八字运势
2. tag=风水常识
3. tag=紫微斗数
4. tag=每日卦象
5. tag=面相学
6. tag=择日指南
7. tag=命理案例
8. tag=生肖运势
9. tag=易经智慧
10. tag=手相揭秘

【每条要求】
- title：18-26 字，有具体指向和悬念感，不标题党、不绝对化
- excerpt：320-480 字，分 3-4 个自然段（用 \\n 分隔）。第一段直击结论，中间讲传统理论依据（引用《周易》《滴天髓》《黄帝内经》《青囊经》等原文并解释），最后给一条可落地的小建议
- 第 4 条「每日卦象」必须给出具体卦名与卦辞解读
- 第 6 条「择日指南」必须使用上面提供的明日真实黄历宜忌，不得编造
- 第 1、8 条如涉及生肖，需覆盖 2-4 个具体生肖

【输出格式】只输出 JSON 数组，10 个对象，每个对象仅含 tag、title、excerpt 三个字段：
[{"tag":"八字运势","title":"...","excerpt":"..."}, ...]""" % (today_str, lunar_txt)

    txt = call_api(
        [{"role": "system", "content": NEWS_SYSTEM}, {"role": "user", "content": user}],
        max_tokens=8000,
        temperature=0.9,
    )
    arr = extract_json(txt)
    if not isinstance(arr, list) or len(arr) < 10:
        raise RuntimeError("news 数量不足: %s" % (len(arr) if isinstance(arr, list) else type(arr)))

    cleaned = []
    for item in arr[:10]:
        cleaned.append({
            "tag": str(item.get("tag", "玄学资讯")).strip(),
            "title": str(item.get("title", "")).strip(),
            "excerpt": str(item.get("excerpt", "")).strip(),
        })
    for c in cleaned:
        if not c["title"] or not c["excerpt"]:
            raise RuntimeError("news 存在空字段: %r" % c)
    return cleaned


ART_SYSTEM = """你是「玄同先生」，国学与传统文化领域的资深作者，文章风格兼具专业深度与可读性。
写作要求：
- 以传统文化科普、国学智慧、环境心理学、处世哲学为定位，不宣扬封建迷信，不承诺超自然效果
- 引用经典原文（《周易》《滴天髓》《黄帝内经》《青囊经》《阳宅三要》等）并给出白话解释
- 有具体案例或历史人物佐证，论证层层递进
- 结语温暖有力量，给读者可落地的行动建议
- 严禁绝对化、恐吓性表述
严格只输出 JSON，不要任何解释文字。"""


def expand_article(a):
    """对篇幅偏短的文章单独扩写"""
    user = """下面这篇文章篇幅偏短（当前约 %d 字），请在保持原有观点、结构、标题和分类完全不变的前提下，把它扩写到 1100-1300 字。

【扩写要求】
- 保留原有核心论点与引用经典，不得删改原意、不得改变标题
- 增补内容：经典原文的完整引用与逐句白话解释、具体案例或历史人物佐证、现代视角的延伸解读、更细致的可操作建议
- 分 5-7 个自然段，段落之间用空行分隔
- 直接输出扩写后的正文，不要任何说明文字、不要 Markdown 代码块、不要重复标题

【原标题】%s
【原文】
%s""" % (len(a["excerpt"]), a["title"], a["excerpt"])

    txt = call_api(
        [{"role": "system", "content": ART_SYSTEM}, {"role": "user", "content": user}],
        max_tokens=4000,
        temperature=0.7,
    )
    t = txt.strip()
    if t.startswith("```"):
        idx = t.find("\n")
        if idx > 0:
            t = t[idx + 1:]
    if t.rstrip().endswith("```"):
        t = t.rstrip()[:-3]
    return t.strip()


def gen_articles(cats, start_id):
    """分批生成，每批 3 篇，保证单篇篇幅足够（一次生成 6 篇会被 max_tokens 截断）"""
    out = []
    BATCH = 3
    for bi in range(0, len(cats), BATCH):
        batch_cats = cats[bi:bi + BATCH]
        cat_lines = "\n".join("%d. cat=%s" % (i + 1, c) for i, c in enumerate(batch_cats))
        user = """请为网站「精选文章」栏目撰写 %d 篇全新深度文章，每篇独立成篇，主题不得重复。

【固定分类，顺序不可变，cat 必须完全照抄】
%s

【每篇要求】
- title：20-28 字，有具体切入角度
- excerpt：**必须 1000-1300 字（硬性要求，少于 1000 字视为不合格）**，分 5-7 个自然段（用 \\n\\n 分隔）。结构：现象/疑问切入 → 传统理论溯源（引经典原文并白话解释）→ 具体案例或历史人物佐证 → 现代视角的合理解读 → 可落地的建议
- summary：55-70 字，一句话概括全文核心观点
- 内容要有真实信息量，避免空泛鸡汤，论证要具体到原文出处和义理

【输出格式】只输出 JSON 数组，%d 个对象，每个对象仅含 cat、title、excerpt、summary 四个字段：
[{"cat":"...","title":"...","excerpt":"...","summary":"..."}, ...]""" % (len(batch_cats), cat_lines, len(batch_cats))

        txt = call_api(
            [{"role": "system", "content": ART_SYSTEM}, {"role": "user", "content": user}],
            max_tokens=8000,
            temperature=0.9,
        )
        arr = extract_json(txt)
        if not isinstance(arr, list) or len(arr) < len(batch_cats):
            raise RuntimeError("articles 数量不足（第 %d 批）" % (bi // BATCH + 1))

        for j, item in enumerate(arr[:len(batch_cats)]):
            out.append({
                "id": start_id + len(out),
                "cat": str(item.get("cat", batch_cats[j])).strip(),
                "title": str(item.get("title", "")).strip(),
                "excerpt": str(item.get("excerpt", "")).strip(),
                "summary": str(item.get("summary", "")).strip(),
            })
        log("  第 %d 批完成，累计 %d 篇" % (bi // BATCH + 1, len(out)))

    # 篇幅不足的单独扩写
    for a in out:
        if len(a["excerpt"]) < 900:
            log("  [补写] %s（当前 %d 字）" % (a["title"][:20], len(a["excerpt"])))
            try:
                new_text = expand_article(a)
                if new_text and len(new_text) > len(a["excerpt"]):
                    a["excerpt"] = new_text
                    log("    -> %d 字" % len(new_text))
            except Exception as e:
                log("    [warn] 补写失败: %r" % e)

    for a in out:
        if not a["title"] or len(a["excerpt"]) < 500:
            raise RuntimeError("article 篇幅异常（%d 字）: %s" % (len(a["excerpt"]), a.get("title")))
    return out


def main():
    if not API_KEY:
        log("ERROR: 缺少环境变量 DEEPSEEK_API_KEY")
        sys.exit(1)

    now = datetime.datetime.now(BJ)
    today = now.date()
    tomorrow = today + datetime.timedelta(days=1)
    today_str = "%d年%d月%d日" % (today.year, today.month, today.day)
    log("开始生成，日期：%s" % today_str)

    # 读现有分类
    cats = []
    if os.path.exists(ARTICLES_PATH):
        try:
            with open(ARTICLES_PATH, "r", encoding="utf-8") as f:
                old = json.load(f)
            cats = [a.get("cat", "") for a in old if a.get("cat")]
        except Exception as e:
            log("[warn] 读取旧 articles.json 失败: %r" % e)
    if len(cats) != 6:
        cats = ["🔥 命理揭秘", "🏠 风水破局", "🐉 奇门遁甲", "💰 财运密码", "❤️ 姻缘天定", "🏥 健康养生"]
    log("分类: %s" % " | ".join(cats))

    lunar_info = get_lunar_info(today, tomorrow)
    log("农历信息: %s" % ("已获取" if lunar_info else "无（降级）"))

    # 1) 新闻
    if os.environ.get("ONLY_ARTICLES") == "1":
        log("[1/2] 跳过新闻生成（ONLY_ARTICLES=1）")
        news = None
    else:
        log("[1/2] 生成今日天机 10 条 ...")
        news = gen_news(today_str, lunar_info)
        log("  OK，%d 条" % len(news))

    # 2) 文章
    log("[2/2] 生成精选文章 6 篇 ...")
    articles = gen_articles(cats, 1)
    log("  OK，%d 篇" % len(articles))

    # 3) 原子写入
    tmp_art = ARTICLES_PATH + ".tmp"
    with open(tmp_art, "w", encoding="utf-8") as f:
        json.dump(articles, f, ensure_ascii=False, indent=2)

    if news is not None:
        news_obj = {"date": today_str, "articles": news}
        tmp_news = NEWS_PATH + ".tmp"
        with open(tmp_news, "w", encoding="utf-8") as f:
            json.dump(news_obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp_news, NEWS_PATH)

    os.replace(tmp_art, ARTICLES_PATH)
    log("写入完成：news.json %d 字节，articles.json %d 字节" % (
        os.path.getsize(NEWS_PATH), os.path.getsize(ARTICLES_PATH)))
    log("全部完成")


if __name__ == "__main__":
    main()
