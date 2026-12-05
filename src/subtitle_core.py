"""小剧场字幕服务 —— 核心领域逻辑（本机、离线、自包含）。

概念
- 场次 show：一场演出，含若干原唱句 line（一句可按 parts 拆成多段）。
- 屏 screen：主屏 / 手持对词屏等，各自一份译文稿，各自刊格。
- 屏格 cell：一次刊出的译文单位，覆盖连续片段；一句可拆多格，多句可合一格。
- 装订组 group：同组的格必须整组一起刊出，不得只刊其中一格。
- 实显回报 report：每屏按“连续可确认的放映位置”回报；回报可延迟、可乱到，
  用屏内单调序号 seq 取舍（序号大者为准，迟到旧报忽略）。
- 勘误 errata：按原唱句范围生效，替换格可改变拆合与装订组。
  已实显的格不可事后改写，也不能把同句当新句首显；实显未核准时不得假设已播
  或未播；边界处由编辑提供独立、注明来历的衔接格（bridge）。

片段状态（相对于某屏）
- displayed：落在已确认的连续放映位置之内（确已实显）。
- fresh     ：从未刊出，或最新回报明确其尚未实显（可安全首刊）。
- unknown   ：已刊出但最新回报未覆盖（实显无从核准，不得假设）。
"""

import json


class ApiError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def fail(status, code, message, details=None):
    raise ApiError(status, code, message, details)


# ---------------------------------------------------------------- 基础

def new_state():
    return {"shows": {}}


def find_show(state, show_id):
    show = state["shows"].get(show_id)
    if show is None:
        fail(404, "show-not-found", "场次不存在: %s" % show_id)
    return show


def find_screen(show, sname):
    scr = show["screens"].get(sname)
    if scr is None:
        fail(404, "screen-not-found", "屏不存在: %s" % sname)
    return scr


def _is_text(s):
    return isinstance(s, str) and bool(s)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def frag_label(frag):
    return "%d#%d" % (frag[0], frag[1])


def lines_of(frags):
    return sorted({f[0] for f in frags})


def intersects(cell, frm, to):
    return any(frm <= f[0] <= to for f in cell["frags"])


# ---------------------------------------------------------------- 登记

def normalize_lines(raw):
    if not isinstance(raw, list) or not raw:
        fail(400, "bad-lines", "lines 必须为非空数组")
    lines = []
    for i, item in enumerate(raw, 1):
        if isinstance(item, str):
            text, parts = item, 1
        elif isinstance(item, dict):
            text = item.get("text")
            parts = item.get("parts", 1)
        else:
            fail(400, "bad-lines", "第 %d 句格式错误" % i)
        if not _is_text(text):
            fail(400, "bad-lines", "第 %d 句需要非空 text" % i)
        if not _is_int(parts) or parts < 1:
            fail(400, "bad-lines", "第 %d 句 parts 必须为正整数" % i)
        lines.append({"n": i, "text": text, "parts": parts})
    return lines


def expand_covers(lines, covers):
    """把 covers 展开为有序片段表 [[line, part], ...]。"""
    if not isinstance(covers, list) or not covers:
        fail(400, "bad-covers", "covers 必须为非空数组")
    frags = []
    for cov in covers:
        if not isinstance(cov, dict):
            fail(400, "bad-covers", "covers 元素必须为对象")
        line = cov.get("line")
        if not _is_int(line) or not 1 <= line <= len(lines):
            fail(400, "bad-covers", "唱句号超出范围: %r" % (line,))
        nparts = lines[line - 1]["parts"]
        if "part" in cov:
            p = cov.get("part")
            if not _is_int(p) or not 1 <= p <= nparts:
                fail(400, "bad-covers", "唱句 %d 的段号超出范围: %r" % (line, p))
            frags.append([line, p])
        else:
            frags.extend([line, p] for p in range(1, nparts + 1))
    seen = set()
    for f in frags:
        t = tuple(f)
        if t in seen:
            fail(400, "bad-covers", "片段重复: %s" % frag_label(f))
        seen.add(t)
    frags.sort()
    return frags


def normalize_cells(lines, raw_cells, lo=None, hi=None):
    """校验并规范化一组格：有序、不交叠、（可选）落在片段区间 [lo, hi] 内。"""
    if not isinstance(raw_cells, list):
        fail(400, "bad-cells", "cells 必须为数组")
    out = []
    ids = set()
    last = None
    for rc in raw_cells:
        if not isinstance(rc, dict):
            fail(400, "bad-cell", "格必须为对象")
        cid = rc.get("id")
        if not _is_text(cid):
            fail(400, "bad-cell", "每格需要非空 id")
        if cid in ids:
            fail(400, "bad-cell", "格 id 重复: %s" % cid)
        ids.add(cid)
        text = rc.get("text")
        if not _is_text(text):
            fail(400, "bad-cell", "格 %s 需要非空 text" % cid)
        group = rc.get("group")
        if group is not None and not _is_text(group):
            fail(400, "bad-cell", "格 %s 的 group 必须为非空字符串或缺省" % cid)
        frags = expand_covers(lines, rc.get("covers"))
        if lo is not None:
            for f in frags:
                if f < lo or f > hi:
                    fail(400, "bad-cell",
                         "格 %s 的片段 %s 超出勘误范围" % (cid, frag_label(f)))
        if last is not None and frags[0] <= last:
            fail(400, "bad-cell", "格 %s 与前格交叠或乱序" % cid)
        last = frags[-1]
        out.append({"id": cid, "covers": rc.get("covers"), "frags": frags,
                    "text": text, "group": group, "origin": None})
    seen_groups = set()
    prev = None
    for c in out:
        g = c["group"]
        if g is not None:
            if g in seen_groups and g != prev:
                fail(400, "bad-cell", "装订组 %s 的格不连续" % g)
            seen_groups.add(g)
        prev = g
    return out


def create_show(state, spec):
    if not isinstance(spec, dict):
        fail(400, "bad-show", "请求体必须为对象")
    sid = spec.get("show")
    if not _is_text(sid):
        fail(400, "bad-show", "需要非空 show 标识")
    if sid in state["shows"]:
        fail(409, "show-exists", "场次已存在: %s" % sid)
    lines = normalize_lines(spec.get("lines"))
    screens_spec = spec.get("screens")
    if not isinstance(screens_spec, dict) or not screens_spec:
        fail(400, "bad-screens", "screens 必须为非空对象")
    screens = {}
    for name, ss in screens_spec.items():
        if not isinstance(ss, dict):
            fail(400, "bad-screens", "屏 %s 的登记必须为对象" % name)
        cells = normalize_cells(lines, ss.get("cells"))
        for c in cells:
            c["origin"] = {"kind": "base"}
        screens[name] = {"plan": cells, "served": [], "report": None}
    state["shows"][sid] = {"id": sid, "lines": lines, "screens": screens,
                           "errata": {}, "errata_order": []}
    return {"show": sid, "lines": len(lines),
            "fragments": sum(l["parts"] for l in lines),
            "screens": {n: {"cells": len(s["plan"])} for n, s in screens.items()}}


# ---------------------------------------------------------------- 状态判定

def frag_status(scr, frag):
    """片段相对于某屏的实显状态：displayed / fresh / unknown。"""
    rep = scr["report"]
    upto = rep["upto"] if rep else 0
    known = rep["known_served"] if rep else 0
    positions = [e["pos"] for e in scr["served"] if frag in e["frags"]]
    if any(p <= upto for p in positions):
        return "displayed"
    if positions and all(p <= known for p in positions):
        return "fresh"      # 最新回报明确：这些已刊格尚未实显
    if positions:
        return "unknown"    # 已刊出但回报未覆盖，无从核准
    return "fresh"          # 从未刊出


def classify_cell(scr, cell):
    """格的整体判定：
    - drop    ：全部片段已实显（内容已播，不得改写、不得重播，直接退役）
    - blocked ：含已实显片段（整格不能首刊；余下未播片段需要衔接格）
    - held    ：含实显未核准片段（不得假设已播或未播，暂缓）
    - clear   ：可安全首刊
    """
    disp, unk, fresh = [], [], []
    for f in cell["frags"]:
        st = frag_status(scr, f)
        if st == "displayed":
            disp.append(f)
        elif st == "unknown":
            unk.append(f)
        else:
            fresh.append(f)
    if disp and len(disp) == len(cell["frags"]):
        return {"kind": "drop", "displayed": disp, "unknown": [], "fresh": []}
    if disp:
        return {"kind": "blocked", "displayed": disp, "unknown": unk, "fresh": fresh}
    if unk:
        return {"kind": "held", "displayed": [], "unknown": unk, "fresh": fresh}
    return {"kind": "clear", "displayed": [], "unknown": [], "fresh": fresh}


def public_cell(c):
    return {"id": c["id"], "covers": c["covers"],
            "fragments": [list(f) for f in c["frags"]],
            "text": c["text"], "group": c["group"], "origin": c["origin"]}


def served_snapshot(c, pos):
    """刊出即入史，内容快照此后不可改写。"""
    return {"id": c["id"], "covers": c["covers"],
            "frags": [list(f) for f in c["frags"]],
            "text": c["text"], "group": c["group"],
            "origin": c["origin"], "pos": pos}


def public_served(e):
    pub = public_cell(e)
    pub["pos"] = e["pos"]
    return pub


def bridge_covered(scr, source_id):
    """某来源格已被衔接格覆盖的片段集合。"""
    covered = set()
    for c in scr["plan"]:
        o = c["origin"]
        if o and o.get("kind") == "bridge" and o.get("source") == source_id:
            covered.update(tuple(f) for f in c["frags"])
    return covered


def remaining_needs(scr, cell, cls):
    covered = bridge_covered(scr, cell["id"])
    return [f for f in cls["fresh"] if tuple(f) not in covered]


def bridge_required(scr, sname, only_errata=None):
    """服务须提出需要衔接的准确唱句和屏别。"""
    req = []
    for c in scr["plan"]:
        if only_errata and c["origin"].get("errata") != only_errata:
            continue
        cls = classify_cell(scr, c)
        if cls["kind"] != "blocked":
            continue
        need = remaining_needs(scr, c, cls)
        if need:
            req.append({"screen": sname,
                        "lines": lines_of(need),
                        "fragments": [list(f) for f in need],
                        "source_cell": c["id"],
                        "errata": c["origin"].get("errata"),
                        "reason": "新格含已实显唱句，确未刊出的余句须以独立衔接格刊出"})
    return req


def build_units(plan):
    """把计划切成刊出单元：同组装订格为一个单元，散格各自为单元。"""
    units = []
    i = 0
    while i < len(plan):
        g = plan[i]["group"]
        if g is None:
            units.append([plan[i]])
            i += 1
        else:
            j = i
            while j < len(plan) and plan[j]["group"] == g:
                j += 1
            units.append(plan[i:j])
            i = j
    return units


# ---------------------------------------------------------------- 取下一格

def serve_next(state, show_id, sname):
    """取下一格：刊出下一个可刊单元（装订组整组刊出）。
    暂缓/受阻的单元不刊但如实回报；与歧义无关的格继续刊。"""
    show = find_show(state, show_id)
    scr = find_screen(show, sname)
    held, blocked, dropped = [], [], []
    batch_entries = None
    remove_ids = set()
    for unit in build_units(scr["plan"]):
        live = []
        for c in unit:
            cls = classify_cell(scr, c)
            if cls["kind"] == "drop":
                dropped.append(c["id"])
                remove_ids.add(c["id"])
            else:
                live.append((c, cls))
        if not live:
            continue
        kinds = {cls["kind"] for _, cls in live}
        if kinds == {"clear"}:
            batch_entries = []
            for c, _ in live:
                remove_ids.add(c["id"])
                entry = served_snapshot(c, len(scr["served"]) + 1)
                scr["served"].append(entry)
                batch_entries.append(entry)
            break
        blocking = [c["id"] for c, cls in live if cls["kind"] in ("held", "blocked")]
        for c, cls in live:
            if cls["kind"] == "blocked":
                blocked.append({"id": c["id"], "covers": c["covers"],
                                "reason": "contains-displayed",
                                "displayed": cls["displayed"],
                                "pending": cls["unknown"],
                                "needs_bridge": remaining_needs(scr, c, cls)})
            elif cls["kind"] == "held":
                held.append({"id": c["id"], "covers": c["covers"],
                             "reason": "display-unverified",
                             "waiting_on": cls["unknown"]})
            else:
                held.append({"id": c["id"], "covers": c["covers"],
                             "reason": "binding-group-waits",
                             "group": c["group"], "waiting_for": blocking})
    if remove_ids:
        scr["plan"] = [c for c in scr["plan"] if c["id"] not in remove_ids]
    rep = scr["report"]
    return {"show": show_id, "screen": sname,
            "served": [public_served(e) for e in (batch_entries or [])],
            "held": held, "blocked": blocked, "dropped": dropped,
            "bridge_required": bridge_required(scr, sname),
            "position": {"served": len(scr["served"]),
                         "confirmed": rep["upto"] if rep else None,
                         "known_served": rep["known_served"] if rep else None}}


# ---------------------------------------------------------------- 实显回报

def add_report(state, show_id, spec):
    """实显回报：{screen, seq, upto, known_served?, report_id?}。
    upto 为连续可确认的放映位置；known_served 表示该回报确切知晓的已刊格数
    （(upto, known_served] 区间被明确为尚未实显）。回报可延迟、可乱到：
    以 seq 大者为准，迟到旧报忽略。"""
    show = find_show(state, show_id)
    if not isinstance(spec, dict):
        fail(400, "bad-report", "请求体必须为对象")
    sname = spec.get("screen")
    if not _is_text(sname):
        fail(400, "bad-report", "需要 screen 字段")
    scr = find_screen(show, sname)
    seq = spec.get("seq")
    upto = spec.get("upto")
    known = spec.get("known_served", upto)
    if not _is_int(seq) or seq < 1:
        fail(400, "bad-report", "seq 必须为正整数")
    if not _is_int(upto) or upto < 0:
        fail(400, "bad-report", "upto 必须为非负整数")
    if not _is_int(known) or known < upto:
        fail(400, "bad-report", "known_served 必须为不小于 upto 的整数")
    nserved = len(scr["served"])
    if upto > nserved:
        fail(409, "bad-report",
             "确认位置 %d 超出已刊出格数 %d" % (upto, nserved))
    if known > nserved:
        fail(409, "bad-report",
             "known_served %d 超出已刊出格数 %d" % (known, nserved))
    rep = scr["report"]
    if rep is not None:
        if seq < rep["seq"]:
            return _report_result(show_id, sname, scr, applied=False, stale=True)
        if seq == rep["seq"]:
            if rep["upto"] == upto and rep["known_served"] == known:
                return _report_result(show_id, sname, scr, applied=False,
                                      stale=False, duplicate=True)
            fail(409, "bad-report", "序号 %d 的回报与已收回报内容冲突" % seq)
    scr["report"] = {"seq": seq, "upto": upto, "known_served": known,
                     "report_id": spec.get("report_id")}
    return _report_result(show_id, sname, scr, applied=True, stale=False)


def _report_result(show_id, sname, scr, applied, stale, duplicate=False):
    rep = scr["report"]
    return {"show": show_id, "screen": sname,
            "applied": applied, "stale": stale, "duplicate": duplicate,
            "position": {"served": len(scr["served"]),
                         "confirmed": rep["upto"] if rep else None,
                         "known_served": rep["known_served"] if rep else None}}


# ---------------------------------------------------------------- 勘误

def submit_errata(state, show_id, spec):
    """提交勘误：按原唱句范围生效，替换格可改变拆合与装订组。"""
    show = find_show(state, show_id)
    if not isinstance(spec, dict):
        fail(400, "bad-errata", "请求体必须为对象")
    rng = spec.get("range")
    if not isinstance(rng, dict):
        fail(400, "bad-range", "需要 range: {\"from\": n, \"to\": m}")
    frm, to = rng.get("from"), rng.get("to")
    nlines = len(show["lines"])
    if not _is_int(frm) or not _is_int(to) or not 1 <= frm <= to <= nlines:
        fail(400, "bad-range", "勘误范围超出唱句 1..%d" % nlines)
    eid = spec.get("errata_id")
    if eid is None:
        eid = "e%d" % (len(show["errata_order"]) + 1)
    if not _is_text(eid):
        fail(400, "bad-errata", "errata_id 必须为非空字符串")
    fingerprint = json.dumps({"range": {"from": frm, "to": to},
                              "screens": spec.get("screens")},
                             sort_keys=True, ensure_ascii=False)
    if eid in show["errata"]:
        rec = show["errata"][eid]
        if rec["fingerprint"] == fingerprint:
            return 200, errata_view(state, show_id, eid)
        fail(409, "errata-exists", "勘误 %s 已存在且内容不同" % eid)
    screens_spec = spec.get("screens")
    if not isinstance(screens_spec, dict) or not screens_spec:
        fail(400, "bad-errata", "screens 必须为非空对象")
    for sname in screens_spec:
        find_screen(show, sname)
    lo = [frm, 1]
    hi = [to, show["lines"][to - 1]["parts"]]

    # 第一阶段：全部校验（不做任何修改）
    prepared = {}
    for sname, sspec in screens_spec.items():
        if not isinstance(sspec, dict):
            fail(400, "bad-errata", "屏 %s 的勘误必须为对象" % sname)
        scr = show["screens"][sname]
        cells = normalize_cells(show["lines"], sspec.get("cells", []), lo, hi)
        taken = {c["id"] for c in scr["plan"]} | {e["id"] for e in scr["served"]}
        for c in cells:
            if c["id"] in taken:
                fail(400, "bad-cell", "格 id 与既有格冲突: %s" % c["id"])
        affected = [c for c in scr["plan"] if intersects(c, frm, to)]
        aff_ids = {c["id"] for c in affected}
        groups = {}
        for c in scr["plan"]:
            if c["group"]:
                groups.setdefault(c["group"], []).append(c["id"])
        for g, members in groups.items():
            hit = [m for m in members if m in aff_ids]
            if hit and len(hit) < len(members):
                fail(409, "group-split",
                     "勘误范围切割装订组 %s，请把整组纳入范围或避开该组" % g)
        for g in {c["group"] for c in cells if c["group"]}:
            if g in groups:
                fail(400, "bad-cell", "装订组 id 与现有组冲突: %s" % g)
        raw_bridges = sspec.get("bridges", [])
        if not isinstance(raw_bridges, list):
            fail(400, "bad-bridge", "bridges 必须为数组")
        covered_by_src = {}
        bridge_cells = []
        for bs in raw_bridges:
            src_id = bs.get("source") if isinstance(bs, dict) else None
            if not _is_text(src_id):
                fail(400, "bad-bridge", "衔接格必须注明来源(source)")
            src_cell = next((c for c in cells if c["id"] == src_id), None)
            if src_cell is None:
                fail(400, "bad-bridge",
                     "衔接来源 %s 不是本次勘误的替换格" % src_id)
            covered = covered_by_src.setdefault(src_id, set())
            b = validate_bridge(scr, show, eid, frm, to, bs, src_cell,
                                covered, taken)
            covered.update(tuple(f) for f in b["frags"])
            bridge_cells.append(b)
        prepared[sname] = (cells, bridge_cells, raw_bridges)

    # 第二阶段：应用
    applied = {}
    for sname, (cells, bridge_cells, raw_bridges) in prepared.items():
        scr = show["screens"][sname]
        affected = [c for c in scr["plan"] if intersects(c, frm, to)]
        aff_ids = {c["id"] for c in affected}
        idx = next((i for i, c in enumerate(scr["plan"]) if c["id"] in aff_ids),
                   len(scr["plan"]))
        scr["plan"] = [c for c in scr["plan"] if c["id"] not in aff_ids]
        rep = scr["report"]
        upto = rep["upto"] if rep else 0
        kept = [e["id"] for e in scr["served"]
                if e["pos"] <= upto and intersects(e, frm, to)]
        unverified = [e["id"] for e in scr["served"]
                      if e["pos"] > upto and intersects(e, frm, to)]
        inserted, dropped = [], []
        for c in cells:
            c["origin"] = {"kind": "errata", "errata": eid}
            if classify_cell(scr, c)["kind"] == "drop":
                dropped.append(c["id"])
            else:
                inserted.append(c)
        scr["plan"][idx:idx] = inserted
        for b in bridge_cells:
            insert_bridge(scr["plan"], b)
        applied[sname] = {"replaced": [c["id"] for c in affected],
                          "kept_displayed": kept,
                          "served_unverified": unverified,
                          "dropped": dropped}
    rec = {"id": eid, "range": {"from": frm, "to": to},
           "fingerprint": fingerprint,
           "screens": {s: {"cells": screens_spec[s].get("cells", []),
                           "bridges": list(prepared[s][2])} for s in screens_spec},
           "applied": applied}
    show["errata"][eid] = rec
    show["errata_order"].append(eid)
    return 201, errata_view(state, show_id, eid)


def validate_bridge(scr, show, eid, frm, to, bs, src_cell, covered, taken):
    """校验衔接格：独立、注明来历、只覆盖确未刊出且需要衔接的片段。"""
    if not isinstance(bs, dict):
        fail(400, "bad-bridge", "衔接格必须为对象")
    bid = bs.get("id")
    if not _is_text(bid):
        fail(400, "bad-bridge", "衔接格需要非空 id")
    if bid in taken:
        fail(400, "bad-bridge", "衔接格 id 与既有格冲突: %s" % bid)
    note = bs.get("note")
    if not _is_text(note):
        fail(400, "bad-bridge", "衔接格 %s 必须注明来历(note)" % bid)
    text = bs.get("text")
    if not _is_text(text):
        fail(400, "bad-bridge", "衔接格 %s 需要非空 text" % bid)
    lo = [frm, 1]
    hi = [to, show["lines"][to - 1]["parts"]]
    frags = expand_covers(show["lines"], bs.get("covers"))
    for f in frags:
        if f < lo or f > hi:
            fail(400, "bad-bridge", "衔接格片段 %s 超出勘误范围" % frag_label(f))
    cls = classify_cell(scr, src_cell)
    if cls["kind"] != "blocked":
        fail(400, "bad-bridge",
             "来源格 %s 当前不在已实显边界上，无需衔接" % src_cell["id"])
    need = {tuple(f) for f in cls["fresh"]} - set(covered)
    for f in frags:
        st = frag_status(scr, f)
        if st == "displayed":
            fail(400, "bad-bridge",
                 "衔接格含已实显片段 %s，不得重播" % frag_label(f))
        if st == "unknown":
            fail(400, "bad-bridge",
                 "片段 %s 实显未核准，暂不能衔接" % frag_label(f))
        if tuple(f) not in need:
            fail(400, "bad-bridge",
                 "片段 %s 不在待衔接范围" % frag_label(f))
    taken.add(bid)
    return {"id": bid, "covers": bs.get("covers"), "frags": frags, "text": text,
            "group": None,
            "origin": {"kind": "bridge", "errata": eid,
                       "source": src_cell["id"], "note": note}}


def insert_bridge(plan, bridge):
    src_id = bridge["origin"]["source"]
    pos = None
    for i, c in enumerate(plan):
        o = c["origin"]
        if c["id"] == src_id or (o and o.get("kind") == "bridge"
                                 and o.get("source") == src_id):
            pos = i
    plan.insert((pos + 1) if pos is not None else len(plan), bridge)


def add_bridges(state, show_id, eid, spec):
    """编辑为边界补交独立、注明来历的衔接格。"""
    show = find_show(state, show_id)
    rec = show["errata"].get(eid)
    if rec is None:
        fail(404, "errata-not-found", "勘误不存在: %s" % eid)
    if not isinstance(spec, dict):
        fail(400, "bad-bridge", "请求体必须为对象")
    sname = spec.get("screen")
    if not _is_text(sname):
        fail(400, "bad-bridge", "需要 screen 字段")
    scr = find_screen(show, sname)
    if sname not in rec["screens"]:
        fail(400, "bad-bridge", "勘误 %s 未涉及屏 %s" % (eid, sname))
    raw_cells = spec.get("cells")
    if not isinstance(raw_cells, list) or not raw_cells:
        fail(400, "bad-bridge", "cells 必须为非空数组")
    frm, to = rec["range"]["from"], rec["range"]["to"]
    taken = {c["id"] for c in scr["plan"]} | {e["id"] for e in scr["served"]}
    # 先全部校验，再统一插入
    made = []
    covered_by_src = {}
    for bs in raw_cells:
        src_id = bs.get("source") if isinstance(bs, dict) else None
        if not _is_text(src_id):
            fail(400, "bad-bridge", "衔接格必须注明来源(source)")
        src_cell = next((c for c in scr["plan"]
                         if c["id"] == src_id
                         and c["origin"].get("kind") == "errata"
                         and c["origin"].get("errata") == eid), None)
        if src_cell is None:
            fail(400, "bad-bridge",
                 "衔接来源 %s 不是勘误 %s 的替换格" % (src_id, eid))
        covered = covered_by_src.setdefault(src_id, bridge_covered(scr, src_id))
        b = validate_bridge(scr, show, eid, frm, to, bs, src_cell,
                            covered, taken)
        covered.update(tuple(f) for f in b["frags"])
        made.append((b, bs))
    for b, bs in made:
        insert_bridge(scr["plan"], b)
        rec["screens"][sname]["bridges"].append(bs)
    return {"show": show_id, "errata": eid, "screen": sname,
            "bridges": [public_cell(b) for b, _ in made],
            "bridge_required": bridge_required(scr, sname, only_errata=eid)}


# ---------------------------------------------------------------- 视图

def fragment_provenance(scr, frag):
    """单个片段的当前归属与出处。"""
    st = frag_status(scr, frag)
    served = [e for e in scr["served"] if frag in e["frags"]]
    plan_cell = next((c for c in scr["plan"] if frag in c["frags"]), None)
    prov = {"fragment": list(frag), "line": frag[0], "part": frag[1],
            "status": st}
    if st == "displayed":
        e = served[0]
        prov["origin"] = dict(e["origin"], cell=e["id"])
        prov["served_position"] = e["pos"]
    elif plan_cell is not None:
        prov["origin"] = dict(plan_cell["origin"], cell=plan_cell["id"])
        if served:
            prov["prior"] = [{"cell": e["id"], "position": e["pos"],
                              "origin": e["origin"]} for e in served]
    elif served:
        e = served[-1]
        prov["origin"] = dict(e["origin"], cell=e["id"])
        prov["served_position"] = e["pos"]
        if len(served) > 1:
            prov["prior"] = [{"cell": x["id"], "position": x["pos"],
                              "origin": x["origin"]} for x in served[:-1]]
    else:
        prov["origin"] = None
        prov["uncovered"] = True
    return prov


def errata_view(state, show_id, eid):
    """同一勘误的播放计划和片段出处（重开后返回一致）。"""
    show = find_show(state, show_id)
    rec = show["errata"].get(eid)
    if rec is None:
        fail(404, "errata-not-found", "勘误不存在: %s" % eid)
    frm, to = rec["range"]["from"], rec["range"]["to"]
    screens = {}
    for sname in rec["screens"]:
        scr = show["screens"][sname]
        applied = rec["applied"][sname]
        plan_entries, held, blocked = [], [], []
        for c in scr["plan"]:
            if c["origin"].get("errata") != eid:
                continue
            cls = classify_cell(scr, c)
            entry = public_cell(c)
            entry["classification"] = cls["kind"]
            if cls["kind"] == "held":
                entry["waiting_on"] = cls["unknown"]
                held.append({"id": c["id"], "waiting_on": cls["unknown"]})
            elif cls["kind"] == "blocked":
                entry["displayed"] = cls["displayed"]
                entry["pending"] = cls["unknown"]
                entry["needs_bridge"] = remaining_needs(scr, c, cls)
                blocked.append({"id": c["id"],
                                "displayed": cls["displayed"],
                                "pending": cls["unknown"],
                                "needs_bridge": entry["needs_bridge"]})
            plan_entries.append(entry)
        frags = []
        uncovered = []
        for line in range(frm, to + 1):
            for p in range(1, show["lines"][line - 1]["parts"] + 1):
                prov = fragment_provenance(scr, [line, p])
                frags.append(prov)
                if prov.get("uncovered"):
                    uncovered.append([line, p])
        screens[sname] = {
            "replaced": applied["replaced"],
            "kept_displayed": applied["kept_displayed"],
            "served_unverified": applied["served_unverified"],
            "dropped": applied["dropped"],
            "plan": plan_entries,
            "held": held,
            "blocked": blocked,
            "bridge_required": bridge_required(scr, sname, only_errata=eid),
            "uncovered": uncovered,
            "fragments": frags,
        }
    return {"show": show_id, "errata": eid, "range": rec["range"],
            "screens": screens}


def plan_view(state, show_id, sname):
    show = find_show(state, show_id)
    scr = find_screen(show, sname)
    cells = []
    for c in scr["plan"]:
        cls = classify_cell(scr, c)
        entry = public_cell(c)
        entry["classification"] = cls["kind"]
        if cls["kind"] == "held":
            entry["waiting_on"] = cls["unknown"]
        elif cls["kind"] == "blocked":
            entry["displayed"] = cls["displayed"]
            entry["pending"] = cls["unknown"]
            entry["needs_bridge"] = remaining_needs(scr, c, cls)
        cells.append(entry)
    rep = scr["report"]
    return {"show": show_id, "screen": sname,
            "position": {"served": len(scr["served"]),
                         "confirmed": rep["upto"] if rep else None,
                         "known_served": rep["known_served"] if rep else None},
            "plan": cells,
            "bridge_required": bridge_required(scr, sname)}


def show_overview(state, show_id):
    show = find_show(state, show_id)
    screens = {}
    for name, scr in show["screens"].items():
        rep = scr["report"]
        screens[name] = {
            "position": {"served": len(scr["served"]),
                         "confirmed": rep["upto"] if rep else None,
                         "known_served": rep["known_served"] if rep else None},
            "served": [{"pos": e["pos"], "id": e["id"], "covers": e["covers"],
                        "origin": e["origin"]} for e in scr["served"]],
            "plan": [c["id"] for c in scr["plan"]],
        }
    return {"show": show_id, "lines": show["lines"], "screens": screens,
            "errata": list(show["errata_order"])}
