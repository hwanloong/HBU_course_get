#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
河北大学 当天空教室查询（cookie 登录版）
========================================

只依赖 Python 标准库，不需要 requests。

用法：
  python3 hbu_free_room.py                        # 两校区、全部教学楼、今天、第6-11节
  python3 hbu_free_room.py --campus 1             # 只查五四路校区
  python3 hbu_free_room.py --campus 2 --periods 9
  python3 hbu_free_room.py --day 1                # 明天
  python3 hbu_free_room.py --building 1_9         # 指定第九教学楼
  python3 hbu_free_room.py --out /sdcard/Download/空教室.md

cookie 来自浏览器导出的 Netscape 格式文件（内置浏览器 → cookies(save)）：
  默认读 /sdcard/Android/data/com.agt.tk.hwl/files/dsh/browser/cookies.txt
  可用 --cookies 指定。

核心只有两个请求：
  1) POST .../freeClassroom/today      position=<楼编号>&xqm=<校区名>   # 选择校区/楼，服务端存 session
  2) POST .../freeClassroom/today/<节次逗号分隔>  dayplus=0             # 返回 JSON
     带 X-Requested-With: XMLHttpRequest 才会返回 JSON 而不是整页 HTML

关于 cookie 失效：wengine_vpn_ticketv_hbu_cn 是 WEBVPN 的票据，过期后
脚本会拿到登录页 HTML，此时程序报“cookie 已失效”，重新导出一次 cookie 即可。
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------- 常量配置

# WEBVPN 里教务系统的路径前缀。77726476706e69737468656265737421eaff4b8b69386a45300b87
# 是 WEBVPN 对 zhjw.hbu.cn 的编码；学校换了 webvpn 地址需重新抓一次。
VPN_BASE = ("https://v.hbu.cn/http/"
            "77726476706e69737468656265737421eaff4b8b69386a45300b87")
SYS_BASE = VPN_BASE + "/student/teachingResources/freeClassroom"

DEFAULT_COOKIES = ("/sdcard/Android/data/com.agt.tk.hwl/files/dsh/browser/"
                   "cookies.txt")

# 校区编号 -> 名称（后台 campusNumber）
CAMPUS = {1: "五四路校区", 2: "七一路校区", 4: "裕华路校区"}

# 教学楼编号（楼按钮 onclick 里的 position，形如 <校区>_<楼>）
BUILDINGS = {
    1: [("全部教学楼", "1_n"), ("成教楼", "1_12"), ("第九教学楼", "1_9"),
        ("主楼", "1_10"), ("文苑楼", "1_文苑楼"), ("第八教学楼", "1_8"),
        ("第七教学楼", "1_7"), ("第六教学楼", "1_6"), ("四教", "1_4"),
        ("悦学楼", "1_2"), ("第一教学楼", "1_1"), ("化学楼", "1_0"),
        ("虚拟教室", "1_99"), ("综合教学楼", "1_5"), ("社团", "1_98"),
        ("图书馆", "1_23"), ("理化中心", "1_22"), ("劝学楼", "1_21"),
        ("物理楼", "1_20"), ("北院", "1_19"), ("生科楼", "1_18"),
        ("逸夫楼", "1_17"), ("建工楼", "1_16"), ("多功能馆", "1_14"),
        ("建工新楼", "1_15"), ("逸夫楼(停用)", "1_逸夫楼"),
        ("综合科研楼", "1_25")],
    2: [("全部教学楼", "2_n"), ("C3座", "2_5005"), ("图书馆", "2_T1"),
        ("A3座", "2_5003"), ("A2座", "2_5002"), ("A1座", "2_5001"),
        ("小白楼", "2_小白楼"), ("D1座", "2_D1"), ("C4座", "2_C4"),
        ("虚拟教室", "2_5099"), ("C6座", "2_5031"), ("B5座", "2_5021"),
        ("C1座", "2_5011"), ("C2座", "2_5010"), ("B3座", "2_5004"),
        ("B4座", "2_5009"), ("A6座", "2_5008"), ("A5座", "2_5007"),
        ("D2座", "2_D2"), ("D3座", "2_D3"), ("A4座", "2_5006"),
        ("C5座", "2_C5"), ("D5", "2_D5"), ("D6", "2_D6")],
    4: [("全部教学楼", "4_n")],
}

PERIOD_TIME = {
    1: "08:00-08:45", 2: "08:55-09:40", 3: "10:00-10:45", 4: "10:55-11:40",
    5: "14:00-14:45", 6: "15:25-16:10", 7: "16:20-17:05", 8: "17:15-18:00",
    9: "19:00-19:45", 10: "19:55-20:40", 11: "20:50-21:35",
}

DAY_NAME = {0: "今天", 1: "明天", 2: "后天"}


# ---------------------------------------------------------------- cookie 读取

class SimpleCookieJar:
    """极简 cookie 容器。

    不用 http.cookiejar，是因为它要求 Netscape 文件里 domain_specified 与域名
    是否带点严格一致（浏览器导出的是 v.hbu.cn + TRUE），会直接断言失败。
    """

    def __init__(self):
        self._items = []

    def load_netscape(self, path):
        if not os.path.exists(path):
            raise SystemExit("找不到 cookie 文件：%s" % path)
        n = 0
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) != 7:
                    continue
                domain, _flag, path_, _secure, expires, name, value = parts
                self._items.append({"domain": domain, "path": path_ or "/",
                                    "expires": expires, "name": name,
                                    "value": value})
                n += 1
        if n == 0:
            raise SystemExit("cookie 文件里没有可用条目：%s" % path)
        return n

    def header_for(self, url):
        host = urllib.parse.urlsplit(url).hostname or ""
        out = []
        for c in self._items:
            d = c["domain"].lstrip(".")
            if host == d or host.endswith("." + d):
                out.append("%s=%s" % (c["name"], c["value"]))
        return "; ".join(out)


# ---------------------------------------------------------------- HTTP

class FreeRoomClient:
    def __init__(self, cookies_path, timeout=20, ua=None):
        self.jar = SimpleCookieJar()
        self.n_cookies = self.jar.load_netscape(cookies_path)
        self.timeout = timeout
        self.ua = ua or ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")

    def _request(self, url, data=None, ajax=False):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        headers = {
            "User-Agent": self.ua,
            "Referer": SYS_BASE + "/index",
            "Cookie": self.jar.header_for(url),
            "Accept": ("application/json, text/javascript, */*; q=0.01"
                       if ajax else "text/html,application/xhtml+xml"),
        }
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if ajax:
            headers["X-Requested-With"] = "XMLHttpRequest"
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def select(self, position, xqm):
        """选中校区 + 教学楼；服务端把 position 记在 session 里。"""
        status, html = self._request(SYS_BASE + "/today",
                                    {"position": position, "xqm": xqm})
        if self._looks_like_login(html):
            raise SystemExit("cookie 已失效：返回的是登录页，请重新导出 cookie。")
        if "空闲教室" not in html:
            raise SystemExit("选择校区/教学楼失败（HTTP %s），返回内容不像空闲教室页。"
                             % status)

    def query(self, periods, dayplus=0):
        url = "%s/today/%s" % (SYS_BASE, ",".join(str(p) for p in periods))
        status, text = self._request(url, {"dayplus": dayplus}, ajax=True)
        if self._looks_like_login(text):
            raise SystemExit("cookie 已失效：返回的是登录页，请重新导出 cookie。")
        try:
            return json.loads(text)
        except ValueError:
            raise SystemExit("接口没返回 JSON（HTTP %s），前 200 字：%s"
                             % (status, text[:200].replace("\n", " ")))

    @staticmethod
    def _looks_like_login(text):
        return ("统一认证" in text and "密码" in text) or "wengine-vpn/login" in text


# ---------------------------------------------------------------- 结果整理

def norm_rooms(buildings):
    """整理成 [{building, rooms:[(教室, 座位)]}]，去掉没有空教室的楼。"""
    out = []
    for b in buildings or []:
        name = (b.get("acmcBuildingName") or "").strip()
        rooms = []
        for c in b.get("claroom") or []:
            room = (c.get("classroom") or "").strip()
            seats = (c.get("classNumberOfSeats") or "").strip()
            if room:
                rooms.append((room, seats))
        if rooms:
            out.append({"building": name, "rooms": rooms})
    return out


def fmt_room(room, seats):
    return "%s(%s)" % (room, seats) if seats else room


def print_report(groups, periods, dayplus, show_rooms=True):
    print("河北大学 当天空教室 · %s · 第 %s 节\n"
          % (DAY_NAME.get(dayplus, "今天"), ",".join(str(p) for p in periods)))
    for campus, per_map in groups.items():
        print("=" * 60)
        print("【%s】" % campus)
        for p in periods:
            bl = per_map.get(p, [])
            total = sum(len(b["rooms"]) for b in bl)
            print("\n-- 第%d节 %s  共 %d 间 / %d 栋楼"
                  % (p, PERIOD_TIME.get(p, ""), total, len(bl)))
            if not bl:
                print("   （无空闲教室）")
                continue
            for b in bl:
                if show_rooms:
                    rooms = "、".join(fmt_room(r, s) for r, s in b["rooms"])
                    print("   %s（%d）：%s" % (b["building"],
                                              len(b["rooms"]), rooms))
                else:
                    print("   %s：%d 间" % (b["building"], len(b["rooms"])))
        print()


def write_markdown(path, groups, periods, meta):
    lines = ["# 河北大学 当天空教室查询结果\n", "%s\n" % meta, ""]
    for campus, per_map in groups.items():
        lines.append("\n## %s\n" % campus)
        for p in periods:
            bl = per_map.get(p, [])
            total = sum(len(b["rooms"]) for b in bl)
            lines.append("\n### 第%d节 %s（共 %d 间，%d 栋楼）\n"
                         % (p, PERIOD_TIME.get(p, ""), total, len(bl)))
            if not bl:
                lines.append("- （无空闲教室）\n")
                continue
            for b in bl:
                rooms = "、".join(fmt_room(r, s) for r, s in b["rooms"])
                lines.append("- **%s**（%d 间）：%s"
                             % (b["building"], len(b["rooms"]), rooms))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return path


def build_matrix(groups, periods):
    rows = []
    for campus, per_map in groups.items():
        names = []
        for p in periods:
            for b in per_map.get(p, []):
                if b["building"] not in names:
                    names.append(b["building"])
        if not names:
            continue
        rows.append("\n【%s】" % campus)
        rows.append("%-12s" % "教学楼"
                    + "".join("%7s" % ("第%d节" % p) for p in periods))
        for nm in names:
            line = "%-12s" % nm
            for p in periods:
                cnt = next((len(b["rooms"]) for b in per_map.get(p, [])
                            if b["building"] == nm), 0)
                line += "%7s" % (cnt if cnt else "-")
            rows.append(line)
    return "\n".join(rows)


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="河北大学当天（或明后天）空教室查询，cookie 登录，纯标准库。")
    ap.add_argument("--cookies", default=DEFAULT_COOKIES,
                    help="浏览器导出的 Netscape 格式 cookie 文件路径")
    ap.add_argument("--campus", default="1,2",
                    help="校区编号逗号分隔：1=五四路(本校区) 2=七一路 4=裕华路；默认 1,2")
    ap.add_argument("--building", default=None,
                    help="只查某教学楼，写编号如 1_9（第九教学楼），不给则全部教学楼")
    ap.add_argument("--periods", default="6,7,8,9,10,11",
                    help="节次逗号分隔；默认 6-11（已过节的查不到）")
    ap.add_argument("--day", type=int, default=0, help="0=今天 1=明天 2=后天")
    ap.add_argument("--out", default=None, help="输出 markdown 文件路径")
    ap.add_argument("--matrix", action="store_true", help="额外打印各楼间数矩阵")
    ap.add_argument("--summary", action="store_true", help="只打印每栋楼的间数")
    args = ap.parse_args(argv)

    periods = [int(x) for x in args.periods.split(",") if x.strip()]
    campuses = [int(x) for x in args.campus.split(",") if x.strip()]
    for c in campuses:
        if c not in CAMPUS:
            raise SystemExit("未知校区编号 %s，可选：%s"
                             % (c, ",".join(str(k) for k in CAMPUS)))

    client = FreeRoomClient(args.cookies)
    print("cookie 载入 %d 条，开始查询……\n" % client.n_cookies)

    groups = {}
    for c in campuses:
        name = CAMPUS[c]
        if args.building:
            pos = args.building
            bname = next((n for n, p in BUILDINGS.get(c, []) if p == pos), pos)
        else:
            pos = "%d_n" % c
            bname = "全部教学楼"
        client.select(pos, name)
        # 逐节次单独查：多节次一次性查会把各节的教室混在一起，分不清是哪一节
        per_map = {}
        served = name
        for p in periods:
            sub = client.query([p], dayplus=args.day)
            served = sub.get("curxqm") or served
            per_map[p] = norm_rooms(sub.get("spareroomObjList"))
        groups[served] = per_map
        print("  %s · %s ：已取 %d 个节次"
              % (served, bname, len(per_map)))

    print()
    print_report(groups, periods, args.day, show_rooms=not args.summary)

    if args.matrix:
        print("\n各教学楼空教室间数：")
        print(build_matrix(groups, periods))

    if args.out:
        meta = ("查询时间：%s ｜ 来源：URP 综合教务系统 · 空闲教室查询 · 全部教学楼"
                % DAY_NAME.get(args.day, "今天"))
        write_markdown(args.out, groups, periods, meta)
        print("\n已写入：%s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
