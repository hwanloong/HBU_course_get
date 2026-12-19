# HBU_course_get
河北大学本科课程表的抓取实现，需要登陆本科教务系统以及获取cookie，脚本是最小可执行方案，可以更具实际情况进行迁移。

# Co-Contributor
Claude code & Tinkung Android agent

# HBU_course_get 原理

这是一个**复用浏览器登录状态抓取河北大学本科课程表**的 Python 程序。程序不处理用户名和密码，而是通过浏览器导出的 Cookie 维持教务系统登录状态。

## 整体流程

```text
导出浏览器 Cookie
        ↓
访问河北大学教务系统入口
        ↓
跟随 WEBVPN 重定向
        ↓
打开本学期课表页面
        ↓
从页面中提取动态 AJAX 接口
        ↓
POST 请求课表 JSON 数据
        ↓
解析课程、时间、周次和地点
        ↓
生成 JSON、Markdown、HTML 和日历文件
```

## 运行方式

```bash
python3 fetch_hbu_timetable.py --cookies cookies.txt --out ./hbu_timetable
```

参数说明：

| 参数 | 说明 |
|---|---|
| `--cookies` | Netscape 格式的浏览器 Cookie 文件，默认值为 `cookies.txt` |
| `--out` | 输出目录，默认值为 `hbu_timetable` |

## 核心流程

### 1. 加载浏览器 Cookie

程序使用 Python 标准库中的 `MozillaCookieJar` 加载 Cookie：

```python
jar = MozillaCookieJar(cookie_file)
jar.load(tmp, ignore_discard=True, ignore_expires=True)
```

Cookie 至少需要包含：

```text
wengine_vpn_ticketv_hbu_cn
```

Cookie 文件通常是从浏览器扩展或开发者工具导出的 Netscape 格式。

程序还会修正部分浏览器导出的域名格式：

- 浏览器可能把 `domain_specified` 写成 `TRUE`
- 但域名没有以 `.` 开头
- 这可能导致 `http.cookiejar` 加载失败
- 程序会将符合条件的字段临时改为 `FALSE`

浏览器导出的 Cookie 格式示例：

```text
zhjw.hbu.cn FALSE / TRUE 1700000000 SESSION_ID example
```

### 2. 创建 HTTP 会话

程序使用 `urllib.request` 创建带 Cookie 支持的 HTTP opener：

```python
urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(jar),
    urllib.request.HTTPSHandler(context=ctx),
)
```

其中：

- `HTTPCookieProcessor` 自动保存、发送和更新 Cookie
- `HTTPSHandler` 提供 HTTPS 请求支持
- 程序禁用了 SSL 证书主机名验证和证书校验：

```python
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
```

HTTP 请求会携带移动浏览器风格的 `User-Agent`：

```text
Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36
(KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36
```

### 3. 访问教务系统入口

入口地址：

```text
https://zhjw.hbu.cn/
```

教务系统通常会通过 HTTP 重定向跳转到：

```text
https://v.hbu.cn/http/<随机十六进制值>/...
```

程序调用：

```python
final, _ = http(HOME, opener)
```

其中 `http()` 返回最终重定向后的 URL 和页面内容。

程序使用最终 URL 的目录作为基础路径：

```python
base = final if final.endswith("/") else final.rsplit("/", 1)[0] + "/"
```

### 4. 打开本学期课表页面

程序拼接课表页面地址：

```python
page_url = urllib.parse.urljoin(base, INDEX_PATH)
```

其中：

```python
INDEX_PATH = "student/courseSelect/thisSemesterCurriculum/index"
```

最终请求类似：

```text
https://v.hbu.cn/http/<hex>/student/courseSelect/thisSemesterCurriculum/index
```

程序会检查页面中是否包含：

- `<title>` 标签
- `本学期` 字样

如果没有找到，则可能是：

- Cookie 已过期
- 登录状态失效
- 教务系统页面结构发生变化
- 未登录或需要重新验证

程序会返回状态码 `2`。

### 5. 提取动态 AJAX 接口

课表页面 HTML 中包含类似以下地址：

```text
/student/courseSelect/thisSemesterCurriculum/<动态令牌>/ajaxStudentSchedule/curr/callback
```

程序使用正则表达式匹配：

```python
AJAX_RE = re.compile(
    r"/?student/courseSelect/thisSemesterCurriculum/[0-9A-Za-z]+/"
    r"ajaxStudentSchedule/curr/callback"
)
```

动态令牌可能每次访问都会变化，因此程序不会写死接口地址，而是每次从页面中提取。

提取到接口后，程序会拼接成完整地址：

```python
ajax = urllib.parse.urljoin(base, m.group(0).lstrip("/"))
```

### 6. 请求课表 JSON

程序向提取出的 AJAX 地址发送空的 `POST` 请求：

```python
_, body = http(
    ajax,
    opener,
    data=b"",
    headers={
        "X-Requested-With": "XMLHttpRequest",
        "Referer": page_url,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    },
)
```

请求中包含：

| 请求头 | 作用 |
|---|---|
| `X-Requested-With: XMLHttpRequest` | 表明这是 AJAX 请求 |
| `Referer` | 标识来源课表页面 |
| `Content-Type` | 声明表单编码格式 |
| Cookie | 通过 opener 自动携带登录状态 |

然后解析返回的 JSON：

```python
data = json.loads(body)
```

教务系统课表数据的主要字段是：

```json
{
  "xkxx": []
}
```

其中：

- `xkxx`：已选课程列表
- 每门课程包含课程基本信息
- `timeAndPlaceList` 包含上课时间和地点信息

## 解析课表元数据

程序使用正则表达式从课表 HTML 中提取：

- 姓名
- 学号
- 专业
- 打印日期
- 当前教学周
- 当前星期
- 学期代码

核心逻辑位于 `parse_meta()`：

```python
def parse_meta(html: str) -> dict:
```

它提取的学期代码类似：

```text
2025-2026-1
```

学期代码含义：

| 部分 | 含义 |
|---|---|
| `2025` | 学年起始年份 |
| `2026` | 学年结束年份 |
| `1` | 第一学期 |
| `2` | 第二学期 |

例如：

```text
2025-2026-1
```

表示：

```text
2025—2026 学年第一学期（秋季学期）
```

## 解析课程列表

程序遍历 `xkxx` 中的课程：

```python
blocks = data.get("xkxx") or []

for block in blocks:
    for _key, c in block.items():
```

每门课程会提取：

| 字段 | 教务系统字段 |
|---|---|
| 课程号 | `coureNumber` |
| 课序号 | `coureSequenceNumber` |
| 课程名 | `courseName` |
| 学分 | `unit` |
| 课程属性 | `coursePropertiesName` |
| 课程类别 | `courseCategoryName` |
| 考核方式 | `examTypeName` |
| 教师 | `attendClassTeacher` |
| 选课状态 | `selectCourseStatusName` |

教师名称中的星号会被移除：

```python
teacher = " ".join(
    t.strip("*")
    for t in (c.get("attendClassTeacher") or "").split()
)
```

## 解析上课时间和地点

每门课程的上课安排位于：

```python
c.get("timeAndPlaceList")
```

每条安排包含：

| 字段 | 含义 |
|---|---|
| `classDay` | 星期几 |
| `classSessions` | 开始节次 |
| `continuingSession` | 连续节数 |
| `classWeek` | 周次字符串 |
| `weekDescription` | 周次描述 |
| `campusName` | 校区 |
| `teachingBuildingName` | 教学楼 |
| `classroomName` | 教室 |

### 计算结束节次

```python
s1 = int(t["classSessions"])
s2 = s1 + int(t.get("continuingSession", 1)) - 1
```

例如：

- 开始节次：`1`
- 连续节数：`2`
- 结束节次：`2`

表示第 1、2 节连续上课。

### 解析星期

教务系统中：

```text
1 = 星期一
2 = 星期二
...
7 = 星期日
```

程序转换为：

```python
day = DAY_NAMES[int(t["classDay"]) - 1]
```

同时保存：

```python
"day_idx": int(t["classDay"]) - 1
```

用于 HTML 课表中的星期列定位。

### 解析周次

教务系统的周次可能是一个由 `0` 和 `1` 组成的字符串：

```text
111111111000000000
```

其中：

- 下标加 `1` 对应教学周
- 字符为 `1` 表示该周上课
- 字符为 `0` 表示该周不上课

程序转换为周数组：

```python
weeks = [
    i + 1
    for i, ch in enumerate(t.get("classWeek", ""))
    if ch == "1"
]
```

例如：

```text
111110000
```

可能转换为：

```python
[1, 2, 3, 4, 5]
```

### 组合上课地点

程序从三个字段组合地点：

```python
room = [
    t.get("campusName"),
    t.get("teachingBuildingName"),
    t.get("classroomName"),
]

place = " ".join(
    x
    for x in room
    if x
)
```

最终可能得到：

```text
主校区 第一教学楼 203教室
```

## 节次时间映射

程序内置了河北大学部分节次时间：

| 节次 | 开始时间 | 结束时间 |
|---:|---:|---:|
| 1 | 08:20 | 09:05 |
| 2 | 09:15 | 10:00 |
| 3 | 10:20 | 11:05 |
| 4 | 11:15 | 12:00 |
| 5 | 14:30 | 15:15 |
| 6 | 15:25 | 16:10 |
| 7 | 16:20 | 17:05 |
| 8 | 17:15 | 18:00 |
| 9 | 19:00 | 19:45 |
| 10 | 19:55 | 20:40 |
| 11 | 20:50 | 21:35 |

根据开始和结束节次，程序可以得到课程时间：

```python
"start": SEC_TIMES[s1][0],
"end": SEC_TIMES[s2][1],
```

例如第 `1-2` 节：

```text
08:20-10:00
```

## 计算第 1 周周一

课表页面会包含：

- 打印日期
- 当前教学周
- 打印时对应的星期

程序使用这些信息反推第 1 周周一：

```python
return d - timedelta(
    days=(w - 1) * 7 + DAY_NAMES.index(wd)
)
```

例如：

- 打印日期：2025-10-08
- 当前教学周：第 5 周
- 星期：星期三

推算：

```text
第 5 周星期三
=
第 1 周周一 + 29 天
```

因此：

```text
第 1 周周一
=
2025-10-08 - 29 天
=
2025-09-09
```

这个日期主要用于生成日历事件。

## 检查课程冲突

程序会两两比较课程安排：

```python
common = sorted(
    set(a["weeks"]) &
    set(b["weeks"])
)
```

只有同时满足以下条件才会被判断为冲突：

- 两门课在同一星期
- 周次存在交集
- 上课节次存在交集
- 不属于同一门课程

节次冲突判断：

```python
lo = max(a["s1"], b["s1"])
hi = min(a["s2"], b["s2"])

if common and lo <= hi:
    conflicts.append(...)
```

冲突记录包括：

- 冲突课程
- 星期
- 重叠周次
- 重叠节次

注意：系统检测到的冲突不一定是真实冲突，程序会在备注中提示以教务处或教师说明为准。

## 检查教室变化

同一门课程可能在不同周次位于不同教室。

程序按以下组合分组：

```python
(course, day, s1, s2)
```

然后检查地点是否变化。

例如：

```text
星期三 第 3-4 节「高等数学」：
第 1-8 周在主校区 201 教室，
第 9-16 周在主校区 305 教室。
```

程序会将连续周次压缩成：

```text
1-8
9-16
```

压缩逻辑位于：

```python
_week_compress()
```

## 检查特殊课程

程序还会生成以下备注：

- 没有上课时间地点的课程
- 同一课程在不同周次更换教室
- 检测到的课程冲突
- 包含“网络教师”的线上课程
- 包含虚拟教室的课程
- 第 1 周周一日期

没有安排时间地点的课程通常可能是：

- 军训
- 实习
- 集中实践
- 未发布具体上课安排的课程

程序仅根据返回数据判断，不能确认课程性质。

## HTML 课表生成

`render_html()` 使用课程名生成固定颜色：

```python
colors = {
    c["name"]: PALETTE[i % len(PALETTE)]
    for i, c in enumerate(model["courses"])
}
```

HTML 页面会生成：

- 周一至周日七列
- 上午、下午、晚上节次
- 彩色课程卡片
- 教室
- 周次
- 节次
- 注意事项
- 打印样式

HTML 中课程按节次渲染：

```python
items = [
    e
    for e in model["entries"]
    if e["day_idx"] == di
    and e["s1"] <= s <= e["s2"]
]
```

并且只在课程的起始节次生成课程卡片：

```python
if e["s1"] != s:
    continue
```

这样多节课程不会重复显示。

## Markdown 课表生成

`render_md()` 生成：

- 学生姓名
- 学期
- 抓取日期
- 课程数量
- 总学分
- 每周课程安排
- 课程明细
- 冲突和注意事项

Markdown 中按星期和节次进行排序：

```python
rows = sorted(
    [
        e
        for e in model["entries"]
        if e["day_idx"] == di
    ],
    key=lambda e: (e["s1"], e["s2"]),
)
```

## JSON 数据生成

程序会生成标准化课表模型：

```json
{
  "term": "",
  "student": "",
  "fetched": "",
  "week1_monday": "",
  "courses": [],
  "entries": [],
  "conflicts": []
}
```

字段说明：

| 字段 | 说明 |
|---|---|
| `term` | 学期名称 |
| `student` | 学生姓名 |
| `fetched` | 抓取时间和教学周信息 |
| `week1_monday` | 第 1 周周一日期 |
| `courses` | 课程明细 |
| `entries` | 展开后的具体上课安排 |
| `conflicts` | 检测到的课程冲突 |

## 日历文件生成

`render_ics()` 会把每条课程安排转换为 iCalendar 格式。

每个教学周都会生成一个独立日历事件：

```python
for e in model["entries"]:
    for wk in e["weeks"]:
```

事件起始日期：

```python
day = w1 + timedelta(
    days=(wk - 1) * 7 + e["day_idx"]
)
```

例如：

- 第 1 周周一：`2025-09-09`
- 第 3 周星期三：第 3 周偏移 14 天，再加星期偏移 2 天

程序会将北京时间转换为 UTC：

```python
datetime(..., tzinfo=timezone(timedelta(hours=8)))
    .astimezone(timezone.utc)
```

因此导入日历时，课程不会因为时区而提前或延后。

每个课程事件包含：

- 课程名称
- 上课地点
- 教师
- 星期
- 节次
- 周次
- 开课周次描述
- 上课前 15 分钟提醒

提醒配置：

```text
TRIGGER:-PT15M
```

表示提前 15 分钟提醒。

## 程序入口

完整主流程位于 `main()`：

```python
def main() -> int:
```

执行顺序：

```python
opener = make_opener(args.cookies)
```

打开教务系统入口：

```python
final, _ = http(HOME, opener)
```

打开课表页面：

```python
_, page = http(page_url, opener)
```

提取动态 AJAX 地址：

```python
m = AJAX_RE.search(page)
```

请求课程 JSON：

```python
_, body = http(ajax, opener, data=b"", headers=...)
data = json.loads(body)
```

解析页面和课程：

```python
meta = parse_meta(page)
model = build_model(data, meta)
notes = build_notes(model)
```

创建输出目录：

```python
os.makedirs(args.out, exist_ok=True)
```

最终生成：

```text
timetable.json
河北大学课表.md
timetable.html
timetable.ics
```

## 程序的核心特点

- 使用浏览器已有登录状态，不模拟账号密码登录
- 使用 Python 标准库，不依赖第三方 HTTP 库
- 自动适配教务系统重定向后的 WEBVPN 地址
- 从页面动态提取 AJAX 接口，不写死令牌
- 解析周次字符串，支持多周和跳周课程
- 反推教学周起始日期
- 支持课程冲突检测
- 支持教室随周次变化
- 支持导出日历和添加上课提醒
- 可同时生成面向机器和面向用户的数据格式

## 使用限制

- 需要先登录教务系统并导出有效 Cookie
- Cookie 过期后需要重新登录并导出
- 若教务系统页面结构或接口发生变化，需要更新正则表达式和字段解析
- 程序依赖教务系统返回的周次、节次和时间格式
- 节次时间是内置时间表，如果学校调整作息时间，需要修改 `SEC_TIMES`
- 系统检测到的课程冲突仅供参考，不代表教务处认定的真实冲突
