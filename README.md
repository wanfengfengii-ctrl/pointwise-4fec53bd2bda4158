# 小剧场字幕服务

本机 HTTP 服务：为同一场次向主屏与手持对词屏刊出两版译文。原唱句可拆译到
多屏格，数句也可合译一格；装订组必须整组刊出，不得只刊其中一格。实显回报
可延迟、可乱到；编辑可在场中提交按原唱句范围生效的勘误，替换格可改变拆合
及装订组。数据离线自包含，仅依赖 Python 标准库，状态持久化在本地 JSON 文件。

## 运行

```bash
# 启动服务（默认 127.0.0.1:8137，数据目录 ./data）
python3 -B src/server.py --host 127.0.0.1 --port 8137 --data data

# 校验（自起服务实例，实际调用业务；失败返回非零）
python3 -B verify.py

# 演示（自起服务实例，走一遍指定场景，含重启后取回同一勘误计划）
python3 -B demo.py
```

`.pointwise-runtime.json`（version 1，kind api）以参数数组登记了
`start`、`verify`、`demo` 三个入口。

## 概念与规则

- **屏格 cell**：一次刊出的译文单位，覆盖连续片段。一句可拆多格
  （`{"line": 2, "part": 1}`），多句可合一格（`covers` 含多句）。
- **装订组 group**：同组的格必须整组一起刊出；勘误范围切割未刊装订组会被
  拒绝（409 `group-split`）。
- **实显回报**：每屏维护连续可确认的放映位置 `upto`；`seq` 为屏内单调序号，
  乱到时序号大者生效，迟到旧报忽略。`known_served` 表示该回报确切知晓的已
  刊格数：区间 `(upto, known_served]` 被明确为尚未实显；超出 `known_served`
  的已刊格为**未核准**。
- **片段状态**：`displayed`（确已实显）/ `fresh`（未刊或明确未播，可首刊）/
  `unknown`（已刊但实显无从核准，不得假设已播或未播）。
- **勘误**：按原唱句范围生效。已实显的格不可改写、同句不得当新句首显；
  未实显的勘误内容在保全装订组的前提下尽早刊出；与歧义无关的格继续刊。
- **边界**：任一屏已实显旧格、新合译格还带确未刊出的唱句时，既不整格删除
  也不重播已播唱句——服务在 `bridge_required` 中提出需要衔接的**准确唱句
  和屏别**，编辑补交独立、注明来历的**衔接格**（bridge）。

## 接口

所有请求与响应均为 JSON（UTF-8）。错误响应：

```json
{"error": {"code": "show-not-found", "message": "场次不存在: x", "details": {}}}
```

### 1. 登记 `POST /shows`

```json
{
  "show": "demo",
  "lines": [{"text": "A 月上柳梢头"}, {"text": "B 人约黄昏后", "parts": 2}, "C …"],
  "screens": {
    "main":     {"cells": [{"id": "m1", "covers": [{"line": 1}], "text": "…", "group": null},
                           {"id": "m2", "covers": [{"line": 2, "part": 1}], "text": "…"}]},
    "handheld": {"cells": []}
  }
}
```

- `lines`：原唱句，字符串或 `{"text", "parts"}`；`parts>1` 表示拆段。
- `covers` 元素：`{"line": n}`（整句）或 `{"line": n, "part": p}`（某段）。
- 格须按片段顺序排列、互不交叠；同组装订格须连续。
- 响应 `201`：`{"show", "lines", "fragments", "screens": {屏: {"cells"}}}`。
- 重复登记返回 `409`。

### 2. 实显回报 `POST /shows/{show}/reports`

```json
{"screen": "main", "seq": 2, "upto": 3, "known_served": 3, "report_id": "r9"}
```

- `upto`：连续可确认的放映位置（已刊序列中前 `upto` 格确已实显）。
- `known_served`（可选，默认等于 `upto`）：该回报确切知晓的已刊格数。
- 响应 `200`：`{"applied", "stale", "duplicate", "position"}`。
  乱到/迟到的旧序号回报返回 `{"applied": false, "stale": true}`；
  同序号同内容为幂等 `duplicate`；同序号异文返回 `409`；
  `upto`/`known_served` 超出已刊格数返回 `409`。

### 3. 勘误 `POST /shows/{show}/errata`

```json
{
  "errata_id": "e1",
  "range": {"from": 1, "to": 3},
  "screens": {
    "main": {"cells": [{"id": "mAB", "covers": [{"line": 1}, {"line": 2}], "text": "…"},
                       {"id": "mC2", "covers": [{"line": 3}], "text": "…"}],
             "bridges": []}
  }
}
```

- 替换格必须落在范围内、有序不交叠，可重新定义装订组。
- `bridges` 可随勘误一并提交，也可事后经专用接口补交（见 4）。
- 响应 `201`（同内容重报为 `200`，同号异文 `409`）：每屏给出
  `replaced`（被替换的未刊旧格）、`kept_displayed`（保留的已实显旧格）、
  `served_unverified`（已刊未核准旧格）、`dropped`（全部已播而退役的替换格）、
  `plan`（新格及其分类）、`held`（实显未核准而暂缓）、`blocked`（含已实显
  唱句而受阻）、`bridge_required`（需要衔接的准确唱句和屏别）、
  `uncovered`（范围内未被覆盖且未实显的唱句）、`fragments`（片段出处）。

### 4. 补交衔接格 `POST /shows/{show}/errata/{eid}/bridges`

```json
{"screen": "main",
 "cells": [{"id": "mB-bridge", "covers": [{"line": 2}], "text": "B（衔接）",
            "source": "mAB",
            "note": "出自勘误 e1 合译格 mAB；A 已实显，B 以独立衔接格补刊"}]}
```

- 衔接格独立成格（不入装订组），必须注明 `source`（本次勘误的替换格）与
  `note`（来历）；只能覆盖该来源格确未刊出且待衔接的片段。
- 含已实显片段、覆盖未核准片段、或超出待衔接范围，均返回 `400`。
- 响应 `201`：`{"bridges": [...], "bridge_required": [...]}`。

### 5. 取下一格 `POST /shows/{show}/screens/{screen}/next`

刊出下一个可刊单元（装订组整组），响应 `200`：

```json
{
  "served": [{"id": "mC2", "covers": [], "fragments": [[3, 1]], "text": "…",
              "group": null, "origin": {"kind": "errata", "errata": "e1"}, "pos": 2}],
  "held":    [{"id": "hAB", "reason": "display-unverified", "waiting_on": [[1, 1]]}],
  "blocked": [{"id": "mAB", "reason": "contains-displayed",
               "displayed": [[1, 1]], "pending": [], "needs_bridge": [[2, 1]]}],
  "dropped": [],
  "bridge_required": [{"screen": "main", "lines": [2], "fragments": [[2, 1]],
                       "source_cell": "mAB", "errata": "e1", "reason": "…"}],
  "position": {"served": 2, "confirmed": 1, "known_served": 1}
}
```

- 暂缓/受阻的单元如实列出但跳过；与歧义无关的格继续刊出。
- `origin.kind`：`base`（登记稿）/ `errata`（勘误替换格）/ `bridge`（衔接格，
  附 `source`、`note` 来历）。

### 6. 查询

- `GET /shows/{show}`：场次总览（各行、各屏刊出历史与位置、勘误列表）。
- `GET /shows/{show}/screens/{screen}/plan`：该屏当前刊出计划（含分类与
  衔接需求）。
- `GET /shows/{show}/errata/{eid}`：同一勘误的播放计划和片段出处
  （`fragments[].origin` 标明每句当前归属：旧格 / 替换格 / 衔接格及其来历）。
  状态持久化在 `<data>/state.json`，**重启后返回一致**。
- `GET /health`：存活检查。

## 演示场景（`python3 -B demo.py`）

主屏已确认旧 A，手持屏关于 A 的回报在途；勘误 e1 把 A+B 合译一格、C 独立：

1. 主屏：合译格含已实显的 A → 受阻，服务提出**主屏、唱句 B** 的衔接需求；
   C 继续刊出。
2. 手持屏：A 实显未核准 → 合译格暂缓首刊；C 继续刊出。
3. 编辑补交注明来历的 B 衔接格 → 主屏刊出。
4. 在途回报到达（A 未播）→ 歧义解除，手持屏**续接原案**首刊合译格。
5. 重启服务后取回同一勘误的播放计划与片段出处，与重启前一致。
