#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
河北大学 URP 教务系统（v.hbu.cn 网页 VPN）课表抓取脚本

用法：
    python3 fetch_hbu_timetable.py --cookies cookies.txt --out ./hbu_timetable

前提：在内置浏览器登录 https://zhjw.hbu.cn/ 后导出 Netscape 格式 cookies.txt
（至少包含 wengine_vpn_ticketv_hbu_cn）。

流程：
    https://zhjw.hbu.cn/  --302-->  https://v.hbu.cn/http/<hex>/...
      GET  <base>/student/courseSelect/thisSemesterCurriculum/index
      POST <base>/student/courseSelect/thisSemesterCurriculum/<token>/ajaxStudentSchedule/curr/callback
      -> 生成 timetable.json / 河北大学课表.md / timetable.html / timetable.ics
"""
from __future__ import annotations

import argparse
import html as html_mod
import json
import os
import re
import ssl
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from http.cookiejar import MozillaCookieJar

HOME = "https://zhjw.hbu.cn/"
INDEX_PATH = "student/courseSelect/thisSemesterCurriculum/index"
AJAX_RE = re.compile(
    r"/?student/courseSelect/thisSemesterCurriculum/[0-9A-Za-z]+/ajaxStudentSchedule/curr/callback"
)
UA = (
    "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36"
)

DAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
SEC_TIMES = {
    1: ("08:20", "09:05"),
    2: ("09:15", "10:00"),
    3: ("10:20", "11:05"),
    4: ("11:15", "12:00"),
    5: ("14:30", "15:15"),
    6: ("15:25", "16:10"),
    7: ("16:20", "17:05"),
    8: ("17:15", "18:00"),
    9: ("19:00", "19:45"),
    10: ("19:55", "20:40"),
    11: ("20:50", "21:35"),
}
PALETTE = [
    "#4e79a7", "#59a14f", "#e15759", "#b07aa1", "#edc948", "#76b7b2",
    "#86bcb6", "#8c6d31", "#5b8ff9", "#f28e2b", "#9c755f", "#e377c2", "#7f7f7f",
]


# --------------------------------------------------------------------------- HTTP

def _normalize_cookie_file(path: str) -> str:
    """浏览器导出的 cookies.txt 可能 domain_specified=TRUE 但域名不带点，
    http.cookiejar 会直接 LoadError，这里统一改成 FALSE 再加载。"""
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.strip() and not ln.startswith("#"):
                parts = ln.rstrip("\r\n").split("\t")
                if len(parts) == 7 and parts[1] == "TRUE" and not parts[0].startswith("."):
                    parts[1] = "FALSE"
                    ln = "\t".join(parts) + "\n"
            out.append(ln)
    fd, tmp = tempfile.mkstemp(suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as w:
        w.writelines(out)
    return tmp


def make_opener(cookie_file: str) -> urllib.request.OpenerDirector:
    jar = MozillaCookieJar(cookie_file)
    tmp = _normalize_cookie_file(cookie_file)
    try:
        jar.load(tmp, ignore_discard=True, ignore_expires=True)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.HTTPSHandler(context=ctx),
    )


def http(url: str, opener, data: bytes | None = None, headers: dict | None = None,
         timeout: int = 40):
    hdr = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
    if headers:
        hdr.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdr)
    with opener.open(req, timeout=timeout) as r:
        return r.geturl(), r.read().decode("utf-8", "replace")


# --------------------------------------------------------------------------- parse

def _find(html: str, pattern: str, default: str = "") -> str:
    m = re.search(pattern, html)
    return m.group(1).strip() if m else default


def parse_meta(html: str) -> dict:
    """从课表页面里取姓名、学号、当前周次、学期代码等。"""
    printed = _find(html, r"打印时间[：:]\s*(\d{4}-\d{2}-\d{2})")
    m = re.search(r"(\d{4}-\d{4})\s*(\S+)\s*第\s*(\d+)\s*周\s*星期([一二三四五六日])", html)
    header = {
        "year": m.group(1) if m else "",
        "term_short": m.group(2) if m else "",
        "week": int(m.group(3)) if m else 0,
        "weekday": ("星期" + m.group(4)) if m else "",
    }
    term_code = _find(html, r"coursetable\.init\(\"mycoursetable\",\s*'([^']+)'\)")
    return {
        "name": _find(html, r"姓名[：:]\s*([^\s<]+)"),
        "student_no": _find(html, r"学号[：:]\s*([0-9A-Za-z]+)"),
        "major": _find(html, r"专业[：:]\s*([^\s<]+)"),
        "printed": printed,
        "term_code": term_code,
        "header": header,
    }


def term_text(meta: dict) -> tuple[str, str]:
    """返回 (学期名, 学年跨度)"""
    code = meta.get("term_code") or ""
    parts = code.split("-")
    if len(parts) >= 3 and parts[0].isdigit():
        year = f"{parts[0]}-{parts[1]}"
        label = {"1": "第一学期（秋）", "2": "第二学期（春）"}.get(parts[2], parts[2])
        return f"{year} 学年{label}", year
    h = meta["header"]
    return f"{h['year']} {h['term_short']}", h["year"]


def week1_monday(meta: dict) -> date | None:
    """教学周第 1 周周一。用 打印日期 - (当前周-1)*7 - 星期偏移 反推。"""
    try:
        d = date.fromisoformat(meta["printed"])
    except Exception:
        return None
    w = meta["header"].get("week") or 0
    wd = meta["header"].get("weekday") or ""
    if not w or wd not in DAY_NAMES:
        return None
    return d - timedelta(days=(w - 1) * 7 + DAY_NAMES.index(wd))


def fmt_credit(v) -> str:
    try:
        f = float(v)
    except Exception:
        return str(v)
    return str(int(f)) if f.is_integer() else ("%g" % f)


def build_model(data: dict, meta: dict) -> dict:
    courses, entries = [], []
    blocks = data.get("xkxx") or []
    for block in blocks:
        for _key, c in block.items():
            cid = c.get("id") or {}
            teacher = " ".join(t.strip("*") for t in (c.get("attendClassTeacher") or "").split())
            course = {
                "code": cid.get("coureNumber", ""),
                "name": c.get("courseName", ""),
                "seq": cid.get("coureSequenceNumber", ""),
                "credit": fmt_credit(c.get("unit", 0)),
                "attr": c.get("coursePropertiesName", ""),
                "cat": c.get("courseCategoryName", ""),
                "exam": c.get("examTypeName") or "—",
                "teacher": teacher,
                "status": c.get("selectCourseStatusName", ""),
                "slots": [],
            }
            for t in c.get("timeAndPlaceList") or []:
                s1 = int(t["classSessions"])
                s2 = s1 + int(t.get("continuingSession", 1)) - 1
                day = DAY_NAMES[int(t["classDay"]) - 1]
                weeks = [i + 1 for i, ch in enumerate(t.get("classWeek", "")) if ch == "1"]
                week_txt = t.get("weekDescription") or ""
                room = [t.get("campusName"), t.get("teachingBuildingName"), t.get("classroomName")]
                place = " ".join(x for x in room if x)
                course["slots"].append(
                    [f"{week_txt}>>{day}>>{s1}-{s2}节", ">>".join(x for x in room if x)]
                )
                entries.append({
                    "course": course["name"],
                    "code": course["code"],
                    "seq": course["seq"],
                    "teacher": teacher,
                    "week_txt": week_txt,
                    "weeks": weeks,
                    "day": day,
                    "day_idx": int(t["classDay"]) - 1,
                    "s1": s1,
                    "s2": s2,
                    "sec_txt": f"{s1}-{s2}节",
                    "start": SEC_TIMES[s1][0],
                    "end": SEC_TIMES[s2][1],
                    "place": place,
                })
            courses.append(course)

    conflicts = []
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            a, b = entries[i], entries[j]
            if a["day"] != b["day"] or a["course"] == b["course"]:
                continue
            common = sorted(set(a["weeks"]) & set(b["weeks"]))
            lo, hi = max(a["s1"], b["s1"]), min(a["s2"], b["s2"])
            if common and lo <= hi:
                conflicts.append({
                    "a": a["course"], "b": b["course"], "day": a["day"],
                    "weeks": common, "sec": f"{lo}-{hi}节",
                })

    term, _year = term_text(meta)
    w1 = week1_monday(meta)
    fetched = meta.get("printed", "")
    h = meta["header"]
    if h.get("week"):
        fetched = f"{fetched}（第{h['week']}周 {h.get('weekday', '')}）"
    return {
        "term": term,
        "student": meta.get("name", ""),
        "fetched": fetched,
        "week1_monday": w1.isoformat() if w1 else "",
        "courses": courses,
        "entries": entries,
        "conflicts": conflicts,
    }


# --------------------------------------------------------------------------- notes

def _week_compress(weeks: list[int]) -> str:
    weeks = sorted(set(weeks))
    out, i = [], 0
    while i < len(weeks):
        j = i
        while j + 1 < len(weeks) and weeks[j + 1] == weeks[j] + 1:
            j += 1
        out.append(str(weeks[i]) if i == j else f"{weeks[i]}-{weeks[j]}")
        i = j + 1
    return ",".join(out)


def build_notes(model: dict) -> list[str]:
    notes = []

    # 同一门课同一节次、随周次换教室
    groups: dict[tuple, list] = {}
    for e in model["entries"]:
        groups.setdefault((e["course"], e["day"], e["s1"], e["s2"]), []).append(e)
    for (course, day, s1, s2), items in groups.items():
        places = []
        for e in items:
            if not places or places[-1][0] != e["place"]:
                places.append((e["place"], list(e["weeks"])))
            else:
                places[-1][1].extend(e["weeks"])
        if len(places) > 1:
            seg = "，".join(
                f"第 {_week_compress(w)} 周在{pl}" for pl, w in places
            )
            notes.append(f"{day} {s1}-{s2}节「{course}」：{seg}。")

    # 时间冲突
    for c in model["conflicts"]:
        notes.append(
            f"系统检测到 **{c['day']} {c['sec']}重叠**：{c['a']} 与 {c['b']} 在第 "
            f"{_week_compress(c['weeks'])} 周同时上课，请以教务处通知/老师说明为准。"
        )

    # 没有排时间的课程
    for c in model["courses"]:
        if not c["slots"]:
            notes.append(f"「{c['name']}」（{c['credit']} 学分）暂无上课时间地点，通常为集中军训。")

    # 网络教师
    if any("网络教师" in c["teacher"] or "虚拟教室" in "".join(s[1] for s in c["slots"])
           for c in model["courses"]):
        notes.append("「网络教师」课程为线上学习（超星学习通）。")

    if model["week1_monday"]:
        notes.append(f"教学周：第 1 周从 {model['week1_monday']}（周一）起算。")
    return notes


# --------------------------------------------------------------------------- render

def render_md(model: dict, notes: list[str]) -> str:
    L = []
    L.append(f"# 河北大学 {model['term'].replace('-', '—', 1)}课表")
    L.append("")
    L.append("| 项目 | 内容 |")
    L.append("|---|---|")
    L.append(f"| 姓名 | {model['student']} |")
    L.append(f"| 学期 | {model['term']} |")
    L.append("| 数据来源 | 河北大学本科教务学生端 `https://zhjw.hbu.cn/`（跳转至 `v.hbu.cn` 的 URP 综合教务系统） |")
    L.append(f"| 抓取时间 | {model['fetched']} |")
    L.append(f"| 课程数 | {len(model['courses'])} 门 |")
    total = sum(float(c["credit"]) for c in model["courses"])
    L.append(f"| 总学分 | {fmt_credit(total)} |")
    L.append("")
    L.append("## 一周课表")
    L.append("")
    for di, dn in enumerate(DAY_NAMES):
        rows = sorted([e for e in model["entries"] if e["day_idx"] == di],
                      key=lambda e: (e["s1"], e["s2"]))
        if not rows:
            continue
        L.append(f"### {dn}")
        L.append("")
        L.append("| 节次 | 时间 | 课程 | 周次 | 地点 |")
        L.append("|---|---|---|---|---|")
        for e in rows:
            L.append(f"| 第{e['sec_txt']} | {e['start']}–{e['end']} | {e['course']} | {e['week_txt']} | {e['place']} |")
        L.append("")
    L.append("## 课程明细")
    L.append("")
    L.append("| 课程 | 课程号 | 课序号 | 学分 | 属性 | 类别 | 考核 | 教师 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for c in model["courses"]:
        L.append(f"| {c['name']} | {c['code']} | {c['seq']} | {c['credit']} | {c['attr']} | {c['cat']} | {c['exam']} | {c['teacher']} |")
    L.append("")
    L.append("## 注意事项")
    L.append("")
    for i, n in enumerate(notes, 1):
        L.append(f"{i}. {n}")
    return "\n".join(L) + "\n"


def render_html(model: dict, notes: list[str]) -> str:
    colors = {c["name"]: PALETTE[i % len(PALETTE)] for i, c in enumerate(model["courses"])}
    head = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>河北大学 {model['term']} 课表</title><style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;padding:16px;background:#f5f6f8;color:#1f2328}}
h1{{font-size:19px;margin:0 0 4px}}.sub{{color:#666;font-size:12px;margin-bottom:12px}}
table{{border-collapse:collapse;width:100%;table-layout:fixed;background:#fff}}
th,td{{border:1px solid #e3e6ea;vertical-align:top;padding:4px;font-size:11px}}
th{{background:#eef2f6;font-size:12px;padding:6px 2px}}
td.t{{width:64px;text-align:center;color:#555;font-size:10px;background:#fafbfc}}
.e{{border-radius:4px;padding:4px;margin-bottom:3px;line-height:1.4}}
.e b{{font-size:11.5px}}.p{{color:#444}}.w{{color:#888;font-size:10px}}
.note{{margin-top:14px;background:#fff;border-radius:8px;padding:12px 16px;font-size:12.5px;line-height:1.8}}
@media print{{body{{background:#fff}}.note{{page-break-inside:avoid}}}}
</style></head><body>
<h1>河北大学 {html_mod.escape(model['term'].replace('-', '—', 1))}课表</h1>
<div class="sub">{html_mod.escape(model['student'])} · {len(model['courses'])} 门 / {fmt_credit(sum(float(c['credit']) for c in model['courses']))} 学分 · 第 1 周起 {model['week1_monday']} · 抓取于 {html_mod.escape(model['fetched'])}</div>
<table><thead><tr><th>节次 / 时间</th>"""
    head += "".join(f"<th>{d}</th>" for d in DAY_NAMES) + "</tr></thead><tbody>"

    blocks = [(1, 4, "上午"), (5, 8, "下午"), (9, 11, "晚上")]
    rows_html = []
    for lo, hi, label in blocks:
        for s in range(lo, hi + 1):
            cells = [f'<td class="t">{label}<br><b>{s}</b><br>{SEC_TIMES[s][0]}-{SEC_TIMES[s][1]}</td>']
            for di in range(7):
                items = [e for e in model["entries"] if e["day_idx"] == di and e["s1"] <= s <= e["s2"]]
                if not items or any(e["s1"] != s for e in items):
                    cells.append("<td></td>")
                    continue
                buf = []
                for e in items:
                    col = colors.get(e["course"], "#888")
                    buf.append(
                        f"<div class='e' style='border-left:4px solid {col};background:{col}14'>"
                        f"<b>{html_mod.escape(e['course'])}</b><br>"
                        f"<span class='p'>{html_mod.escape(e['place'])}</span><br>"
                        f"<span class='w'>{html_mod.escape(e['week_txt'])} · 第{e['sec_txt']}</span></div>"
                    )
                cells.append("<td>" + "".join(buf) + "</td>")
            rows_html.append("<tr>" + "".join(cells) + "</tr>")

    note_html = "".join(f"{i}. {html_mod.escape(n).replace('**', '')}<br>" for i, n in enumerate(notes, 1))
    return (head + "".join(rows_html) + "</tbody></table>"
            + f'<div class="note"><b>注意事项</b><br>{note_html}</div></body></html>')


def render_ics(model: dict) -> str:
    L = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//HBU Timetable//CN",
        "CALSCALE:GREGORIAN",
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    w1 = date.fromisoformat(model["week1_monday"]) if model["week1_monday"] else None
    if not w1:
        return "\n".join(L + ["END:VCALENDAR"]) + "\n"
    for e in model["entries"]:
        for wk in e["weeks"]:
            day = w1 + timedelta(days=(wk - 1) * 7 + e["day_idx"])
            sh, sm = map(int, e["start"].split(":"))
            eh, em = map(int, e["end"].split(":"))
            # 北京时间 UTC+8 -> UTC
            ds = datetime(day.year, day.month, day.day, sh, sm, tzinfo=timezone(timedelta(hours=8))) \
                .astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            de = datetime(day.year, day.month, day.day, eh, em, tzinfo=timezone(timedelta(hours=8))) \
                .astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            uid = f"hbu-{e['code']}-{e['seq']}-{e['day_idx']}-{wk}@hbu.edu.cn"
            L += [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{ds}",
                f"DTEND:{de}",
                f"SUMMARY:{e['course']}",
                f"LOCATION:{e['place']}",
                f"DESCRIPTION:{e['teacher']} | 第{wk}周 {e['day']} 第{e['sec_txt']} | {e['week_txt']}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-PT15M",
                "DESCRIPTION:上课提醒",
                "END:VALARM",
                "END:VEVENT",
            ]
    L.append("END:VCALENDAR")
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description="河北大学 URP 课表抓取")
    ap.add_argument("--cookies", default="cookies.txt", help="Netscape 格式 cookies.txt")
    ap.add_argument("--out", default="hbu_timetable", help="输出目录")
    args = ap.parse_args()

    if not os.path.exists(args.cookies):
        print(f"[!] 找不到 cookie 文件：{args.cookies}")
        return 1

    opener = make_opener(args.cookies)
    print("[1/4] 打开入口，跟随 WEBVPN 重定向 ...")
    final, _ = http(HOME, opener)
    base = final if final.endswith("/") else final.rsplit("/", 1)[0] + "/"
    print("     ->", base)

    page_url = urllib.parse.urljoin(base, INDEX_PATH)
    print("[2/4] 打开本学期课表页 ...")
    _, page = http(page_url, opener)
    if "<title>" not in page and "本学期" not in page:
        print("[!] 页面不像课表页，可能登录态已过期。")
        return 2

    m = AJAX_RE.search(page)
    if not m:
        print("[!] 没在页面里找到 ajaxStudentSchedule 接口地址")
        return 3
    ajax = urllib.parse.urljoin(base, m.group(0).lstrip("/"))
    print("[3/4] 请求课表数据接口 ...", ajax)
    _, body = http(ajax, opener, data=b"", headers={
        "X-Requested-With": "XMLHttpRequest",
        "Referer": page_url,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    })
    data = json.loads(body)

    meta = parse_meta(page)
    model = build_model(data, meta)
    notes = build_notes(model)
    print(f"     解析到 {len(model['courses'])} 门课 / {len(model['entries'])} 条时间")

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "timetable.json"), "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "河北大学课表.md"), "w", encoding="utf-8") as f:
        f.write(render_md(model, notes))
    with open(os.path.join(args.out, "timetable.html"), "w", encoding="utf-8") as f:
        f.write(render_html(model, notes))
    with open(os.path.join(args.out, "timetable.ics"), "w", encoding="utf-8") as f:
        f.write(render_ics(model))
    print(f"[4/4] 已写入 {args.out}/ (json / md / html / ics)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
