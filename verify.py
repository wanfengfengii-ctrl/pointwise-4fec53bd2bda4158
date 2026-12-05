#!/usr/bin/env python3
"""验证脚本：实际启动服务并通过 HTTP 调用业务，逐项校验。
任一检查失败即以非零退出码结束。"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(ROOT, "src", "server.py")

FAILURES = []
CHECKS = [0]


def check(name, cond, detail=""):
    CHECKS[0] += 1
    if cond:
        print("  PASS %s" % name)
    else:
        print("  FAIL %s  %s" % (name, detail))
        FAILURES.append(name)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Client:
    def __init__(self, port):
        self.base = "http://127.0.0.1:%d" % port

    def call(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))


def start_server(port, data_dir):
    proc = subprocess.Popen(
        [sys.executable, "-B", SERVER, "--host", "127.0.0.1",
         "--port", str(port), "--data", data_dir],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 10
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/health" % port,
                                        timeout=1) as resp:
                if resp.status == 200:
                    return proc
        except Exception:
            time.sleep(0.05)
    out = proc.stdout.read() if proc.stdout else ""
    proc.kill()
    raise RuntimeError("服务未能启动:\n%s" % out)


def stop_server(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def ids(cells):
    return [c["id"] for c in cells]


def run_checks(port, data_dir):
    c = Client(port)

    print("[T0] 健康检查与未知路由")
    st, body = c.call("GET", "/health")
    check("health 200", st == 200 and body.get("ok") is True, body)
    st, body = c.call("GET", "/nope")
    check("未知路由 404", st == 404 and body["error"]["code"] == "not-found", body)
    st, body = c.call("GET", "/shows/ghost")
    check("未知场次 404", st == 404, body)

    print("[T1] 登记校验")
    st, _ = c.call("POST", "/shows", {"show": "bad", "lines": [], "screens": {}})
    check("空 lines → 400", st == 400)
    st, _ = c.call("POST", "/shows", {"show": "bad", "lines": ["A"],
                                      "screens": {"main": {"cells": [
                                          {"id": "x", "covers": [{"line": 9}],
                                           "text": "t"}]}}})
    check("唱句越界 → 400", st == 400)
    st, _ = c.call("POST", "/shows", {"show": "bad", "lines": ["A"],
                                      "screens": {"main": {"cells": [
                                          {"id": "x", "covers": [{"line": 1, "part": 2}],
                                           "text": "t"}]}}})
    check("段号越界 → 400", st == 400)
    st, _ = c.call("POST", "/shows", {"show": "bad", "lines": ["A", "B"],
                                      "screens": {"main": {"cells": [
                                          {"id": "x", "covers": [{"line": 1}, {"line": 2}], "text": "t"},
                                          {"id": "y", "covers": [{"line": 2}], "text": "t"}]}}})
    check("格交叠 → 400", st == 400)
    st, _ = c.call("POST", "/shows", {"show": "bad", "lines": ["A", "B"],
                                      "screens": {"main": {"cells": [
                                          {"id": "x", "covers": [{"line": 1}], "text": "t"},
                                          {"id": "x", "covers": [{"line": 2}], "text": "t"}]}}})
    check("格 id 重复 → 400", st == 400)
    st, _ = c.call("POST", "/shows", {"show": "bad", "lines": ["A", "B", "C"],
                                      "screens": {"main": {"cells": [
                                          {"id": "x", "covers": [{"line": 1}], "text": "t", "group": "g"},
                                          {"id": "y", "covers": [{"line": 2}], "text": "t"},
                                          {"id": "z", "covers": [{"line": 3}], "text": "t", "group": "g"}]}}})
    check("装订组不连续 → 400", st == 400)
    st, body = c.call("POST", "/shows",
                      {"show": "t1",
                       "lines": ["阿尔法", {"text": "贝塔", "parts": 2}],
                       "screens": {"main": {"cells": [
                           {"id": "a1", "covers": [{"line": 1}], "text": "A"},
                           {"id": "a2", "covers": [{"line": 2, "part": 1}], "text": "B1"},
                           {"id": "a3", "covers": [{"line": 2, "part": 2}], "text": "B2"}]}}})
    check("拆句登记 201", st == 201 and body["fragments"] == 3, body)
    st, _ = c.call("POST", "/shows",
                   {"show": "t1", "lines": ["A"],
                    "screens": {"main": {"cells": [
                        {"id": "a", "covers": [{"line": 1}], "text": "t"}]}}})
    check("重复登记 → 409", st == 409)

    print("[T2] 基本刊出、装订组整组刊出、回报乱到")
    st, _ = c.call("POST", "/shows",
                   {"show": "t2", "lines": ["L1", "L2", "L3", "L4"],
                    "screens": {"main": {"cells": [
                        {"id": "c1", "covers": [{"line": 1}], "text": "一"},
                        {"id": "c2", "covers": [{"line": 2}], "text": "二", "group": "g1"},
                        {"id": "c3", "covers": [{"line": 3}], "text": "三", "group": "g1"},
                        {"id": "c4", "covers": [{"line": 4}], "text": "四"}]}}})
    check("登记 t2", st == 201)
    st, body = c.call("POST", "/shows/t2/screens/main/next")
    check("首格单刊", st == 200 and ids(body["served"]) == ["c1"], body)
    st, body = c.call("POST", "/shows/t2/screens/main/next")
    check("装订组整组刊出", st == 200 and ids(body["served"]) == ["c2", "c3"], body)
    st, body = c.call("POST", "/shows/t2/reports",
                      {"screen": "main", "seq": 1, "upto": 3, "known_served": 3})
    check("回报确认 1..3", st == 200 and body["applied"] is True, body)
    st, body = c.call("POST", "/shows/t2/reports",
                      {"screen": "main", "seq": 1, "upto": 3, "known_served": 3})
    check("同序重报幂等", st == 200 and body["duplicate"] is True, body)
    st, _ = c.call("POST", "/shows/t2/reports",
                   {"screen": "main", "seq": 1, "upto": 2})
    check("同序冲突 → 409", st == 409)
    st, _ = c.call("POST", "/shows/t2/reports",
                   {"screen": "main", "seq": 2, "upto": 99})
    check("确认位置超出已刊 → 409", st == 409)
    st, body = c.call("POST", "/shows/t2/reports",
                      {"screen": "main", "seq": 3, "upto": 3, "known_served": 3})
    check("更高序号生效", st == 200 and body["applied"] is True, body)
    st, body = c.call("POST", "/shows/t2/reports",
                      {"screen": "main", "seq": 2, "upto": 1, "known_served": 1})
    check("迟到旧报忽略", st == 200 and body["stale"] is True
          and body["position"]["confirmed"] == 3, body)
    st, _ = c.call("POST", "/shows/t2/reports", {"screen": "nosuch", "seq": 1, "upto": 0})
    check("未知屏回报 → 404", st == 404)
    st, body = c.call("POST", "/shows/t2/screens/main/next")
    check("末格刊出", st == 200 and ids(body["served"]) == ["c4"], body)
    st, body = c.call("POST", "/shows/t2/screens/main/next")
    check("刊尽返回空", st == 200 and body["served"] == [], body)

    print("[T3] 指定场景：主屏已确认旧 A，手持屏回报在途，勘误 A+B 合译、C 独立")
    st, _ = c.call("POST", "/shows",
                   {"show": "t3", "lines": ["A", "B", "C"],
                    "screens": {
                        "main": {"cells": [
                            {"id": "mA", "covers": [{"line": 1}], "text": "甲A"},
                            {"id": "mB", "covers": [{"line": 2}], "text": "甲B"},
                            {"id": "mC", "covers": [{"line": 3}], "text": "甲C"}]},
                        "handheld": {"cells": [
                            {"id": "hA", "covers": [{"line": 1}], "text": "乙A"},
                            {"id": "hB", "covers": [{"line": 2}], "text": "乙B"},
                            {"id": "hC", "covers": [{"line": 3}], "text": "乙C"}]}}})
    check("登记 t3", st == 201)
    st, body = c.call("POST", "/shows/t3/screens/main/next")
    check("主屏刊旧 A", st == 200 and ids(body["served"]) == ["mA"], body)
    st, body = c.call("POST", "/shows/t3/reports",
                      {"screen": "main", "seq": 1, "upto": 1, "known_served": 1})
    check("主屏确认旧 A 实显", st == 200 and body["applied"] is True, body)
    st, body = c.call("POST", "/shows/t3/screens/handheld/next")
    check("手持屏刊旧 A（回报在途）", st == 200 and ids(body["served"]) == ["hA"], body)

    errata_body = {"errata_id": "e1", "range": {"from": 1, "to": 3},
                   "screens": {
                       "main": {"cells": [
                           {"id": "mAB", "covers": [{"line": 1}, {"line": 2}], "text": "甲AB"},
                           {"id": "mC2", "covers": [{"line": 3}], "text": "甲C"}]},
                       "handheld": {"cells": [
                           {"id": "hAB", "covers": [{"line": 1}, {"line": 2}], "text": "乙AB"},
                           {"id": "hC2", "covers": [{"line": 3}], "text": "乙C"}]}}}
    st, body = c.call("POST", "/shows/t3/errata", errata_body)
    check("勘误 e1 受理", st == 201, body)
    mview = body["screens"]["main"]
    hview = body["screens"]["handheld"]
    mab = next(p for p in mview["plan"] if p["id"] == "mAB")
    check("主屏合译格受阻", mab["classification"] == "blocked", mab)
    check("主屏须衔接唱句 2",
          mview["bridge_required"]
          and mview["bridge_required"][0]["lines"] == [2]
          and mview["bridge_required"][0]["screen"] == "main",
          mview["bridge_required"])
    hab = next(p for p in hview["plan"] if p["id"] == "hAB")
    check("手持屏合译格暂缓", hab["classification"] == "held", hab)
    check("手持屏暂缓原因指向唱句 1", hab.get("waiting_on") == [[1, 1]], hab)
    check("主屏保留已实显旧格", mview["kept_displayed"] == ["mA"], mview)
    check("手持屏旧格刊出未核准", hview["served_unverified"] == ["hA"], hview)

    st, body = c.call("POST", "/shows/t3/errata", errata_body)
    check("勘误重报幂等 200", st == 200, body)
    st, _ = c.call("POST", "/shows/t3/errata",
                   {"errata_id": "e1", "range": {"from": 1, "to": 2},
                    "screens": {"main": {"cells": []}}})
    check("同号异文勘误 → 409", st == 409)

    st, body = c.call("POST", "/shows/t3/screens/main/next")
    check("主屏继续刊 C", st == 200 and ids(body["served"]) == ["mC2"], body)
    check("主屏响应仍要求 B 的衔接",
          body["bridge_required"] and body["bridge_required"][0]["lines"] == [2],
          body["bridge_required"])
    st, body = c.call("POST", "/shows/t3/screens/handheld/next")
    check("手持屏未首刊合译格、继续刊 C",
          st == 200 and ids(body["served"]) == ["hC2"]
          and any(h["id"] == "hAB" for h in body["held"]), body)

    st, _ = c.call("POST", "/shows/t3/errata/e1/bridges",
                   {"screen": "main", "cells": [
                       {"id": "bad1", "covers": [{"line": 1}], "text": "x",
                        "source": "mAB", "note": "n"}]})
    check("衔接格含已实显句 → 400", st == 400)
    st, _ = c.call("POST", "/shows/t3/errata/e1/bridges",
                   {"screen": "main", "cells": [
                       {"id": "bad2", "covers": [{"line": 3}], "text": "x",
                        "source": "mAB", "note": "n"}]})
    check("衔接格超出待衔接范围 → 400", st == 400)
    st, _ = c.call("POST", "/shows/t3/errata/e1/bridges",
                   {"screen": "handheld", "cells": [
                       {"id": "bad3", "covers": [{"line": 2}], "text": "x",
                        "source": "hAB", "note": "n"}]})
    check("暂缓格未上边界不可衔接 → 400", st == 400)
    st, _ = c.call("POST", "/shows/t3/errata/e1/bridges",
                   {"screen": "main", "cells": [
                       {"id": "bad4", "covers": [{"line": 2}], "text": "x",
                        "source": "nosuch", "note": "n"}]})
    check("衔接来源不明 → 400", st == 400)

    st, body = c.call("POST", "/shows/t3/errata/e1/bridges",
                      {"screen": "main", "cells": [
                          {"id": "mBbr", "covers": [{"line": 2}], "text": "甲B（衔接）",
                           "source": "mAB",
                           "note": "出自勘误 e1 合译格 mAB；A 已实显，B 以独立衔接格补刊"}]})
    check("主屏衔接格受理", st == 201 and body["bridge_required"] == [], body)
    st, body = c.call("POST", "/shows/t3/screens/main/next")
    check("主屏刊出 B 衔接格",
          st == 200 and ids(body["served"]) == ["mBbr"]
          and body["served"][0]["origin"]["kind"] == "bridge"
          and body["served"][0]["origin"]["source"] == "mAB", body)

    st, body = c.call("POST", "/shows/t3/reports",
                      {"screen": "handheld", "seq": 1, "upto": 0, "known_served": 1})
    check("在途回报到达（A 未播）", st == 200 and body["applied"] is True, body)
    st, body = c.call("POST", "/shows/t3/screens/handheld/next")
    check("手持屏续接原案首刊合译格",
          st == 200 and ids(body["served"]) == ["hAB"], body)
    st, body = c.call("POST", "/shows/t3/reports",
                      {"screen": "main", "seq": 2, "upto": 3, "known_served": 3})
    check("主屏回报推进到 3", st == 200 and body["applied"] is True, body)

    st, view_before = c.call("GET", "/shows/t3/errata/e1")
    check("取回勘误计划", st == 200, view_before)
    frags = {(f["line"], f["part"]): f
             for f in view_before["screens"]["main"]["fragments"]}
    check("片段出处：主屏句1=旧格已实显",
          frags[(1, 1)]["status"] == "displayed"
          and frags[(1, 1)]["origin"]["cell"] == "mA"
          and frags[(1, 1)]["origin"]["kind"] == "base", frags.get((1, 1)))
    check("片段出处：主屏句2=衔接格",
          frags[(2, 1)]["origin"]["kind"] == "bridge"
          and frags[(2, 1)]["origin"]["cell"] == "mBbr", frags.get((2, 1)))
    check("片段出处：主屏句3=勘误格",
          frags[(3, 1)]["origin"]["kind"] == "errata"
          and frags[(3, 1)]["origin"]["cell"] == "mC2", frags.get((3, 1)))
    st, overview_before = c.call("GET", "/shows/t3")
    check("取回场次总览", st == 200, overview_before)

    print("[T3b] 重启后同一勘误的播放计划与片段出处一致")
    stop_server(g_current_proc[0])
    port2 = free_port()
    proc2 = start_server(port2, data_dir)
    g_current_proc[0] = proc2
    c2 = Client(port2)
    st, view_after = c2.call("GET", "/shows/t3/errata/e1")
    check("重启后勘误视图一致",
          st == 200
          and json.dumps(view_after, sort_keys=True, ensure_ascii=False)
          == json.dumps(view_before, sort_keys=True, ensure_ascii=False))
    st, overview_after = c2.call("GET", "/shows/t3")
    check("重启后场次总览一致",
          st == 200
          and json.dumps(overview_after, sort_keys=True, ensure_ascii=False)
          == json.dumps(overview_before, sort_keys=True, ensure_ascii=False))

    print("[T4] 已实显格不可改写、同句不得当新句首显")
    st, _ = c2.call("POST", "/shows",
                    {"show": "t4", "lines": ["A", "B"],
                     "screens": {"main": {"cells": [
                         {"id": "c1", "covers": [{"line": 1}], "text": "旧A"},
                         {"id": "c2", "covers": [{"line": 2}], "text": "旧B"}]}}})
    check("登记 t4", st == 201)
    c2.call("POST", "/shows/t4/screens/main/next")
    c2.call("POST", "/shows/t4/reports",
            {"screen": "main", "seq": 1, "upto": 1, "known_served": 1})
    st, body = c2.call("POST", "/shows/t4/errata",
                       {"range": {"from": 1, "to": 1},
                        "screens": {"main": {"cells": [
                            {"id": "c1x", "covers": [{"line": 1}], "text": "改写A"}]}}})
    check("改写已实显句的替换格被退役",
          st == 201 and body["screens"]["main"]["dropped"] == ["c1x"], body)
    check("已实显句无重刊计划", body["screens"]["main"]["plan"] == [], body)
    st, body = c2.call("POST", "/shows/t4/screens/main/next")
    check("范围外旧格照常刊出", st == 200 and ids(body["served"]) == ["c2"], body)

    print("[T5] 未核准 → 回报确认为已播 → 转为衔接")
    st, _ = c2.call("POST", "/shows",
                    {"show": "t5", "lines": ["A", "B"],
                     "screens": {"prompt": {"cells": [
                         {"id": "x1", "covers": [{"line": 1}], "text": "一"},
                         {"id": "x2", "covers": [{"line": 2}], "text": "二"}]}}})
    check("登记 t5", st == 201)
    c2.call("POST", "/shows/t5/screens/prompt/next")
    st, body = c2.call("POST", "/shows/t5/errata",
                       {"range": {"from": 1, "to": 2},
                        "screens": {"prompt": {"cells": [
                            {"id": "xAB", "covers": [{"line": 1}, {"line": 2}],
                             "text": "合"}]}}})
    xab = body["screens"]["prompt"]["plan"][0]
    check("回报未到时合译格暂缓", xab["classification"] == "held", xab)
    st, body = c2.call("POST", "/shows/t5/screens/prompt/next")
    check("暂缓期间不首刊", st == 200 and body["served"] == []
          and any(h["id"] == "xAB" for h in body["held"]), body)
    c2.call("POST", "/shows/t5/reports",
            {"screen": "prompt", "seq": 1, "upto": 1, "known_served": 1})
    st, body = c2.call("GET", "/shows/t5/screens/prompt/plan")
    check("确认已播后转为需要衔接",
          st == 200 and body["bridge_required"]
          and body["bridge_required"][0]["lines"] == [2]
          and body["bridge_required"][0]["screen"] == "prompt", body)
    st, body = c2.call("POST", "/shows/t5/errata/e1/bridges",
                       {"screen": "prompt", "cells": [
                           {"id": "xB2", "covers": [{"line": 2}], "text": "二（衔接）",
                            "source": "xAB", "note": "出自勘误 e1 合译格 xAB"}]})
    check("补交衔接格", st == 201, body)
    st, body = c2.call("POST", "/shows/t5/screens/prompt/next")
    check("刊出衔接格", st == 200 and ids(body["served"]) == ["xB2"], body)

    print("[T6] 装订组保全")
    st, _ = c2.call("POST", "/shows",
                    {"show": "t6", "lines": ["A", "B", "C"],
                     "screens": {"main": {"cells": [
                         {"id": "g1a", "covers": [{"line": 1}], "text": "一", "group": "g1"},
                         {"id": "g1b", "covers": [{"line": 2}], "text": "二", "group": "g1"},
                         {"id": "g1c", "covers": [{"line": 3}], "text": "三"}]}}})
    check("登记 t6", st == 201)
    st, body = c2.call("POST", "/shows/t6/errata",
                       {"range": {"from": 2, "to": 2},
                        "screens": {"main": {"cells": [
                            {"id": "n2", "covers": [{"line": 2}], "text": "二改"}]}}})
    check("切割装订组的勘误 → 409", st == 409
          and body["error"]["code"] == "group-split", body)
    st, body = c2.call("POST", "/shows/t6/errata",
                       {"range": {"from": 1, "to": 2},
                        "screens": {"main": {"cells": [
                            {"id": "n1", "covers": [{"line": 1}], "text": "一改", "group": "g2"},
                            {"id": "n2", "covers": [{"line": 2}], "text": "二改", "group": "g2"}]}}})
    check("整组纳入的勘误受理", st == 201, body)
    st, body = c2.call("POST", "/shows/t6/errata",
                       {"range": {"from": 3, "to": 3},
                        "screens": {"main": {"cells": [
                            {"id": "n3", "covers": [{"line": 3}], "text": "三改", "group": "g2"}]}}})
    check("装订组 id 冲突 → 400", st == 400, body)
    st, body = c2.call("POST", "/shows/t6/screens/main/next")
    check("新装订组整组刊出", st == 200 and ids(body["served"]) == ["n1", "n2"], body)

    print("[T7] 范围内未覆盖唱句的提示")
    st, _ = c2.call("POST", "/shows",
                    {"show": "t7", "lines": ["A", "B"],
                     "screens": {"main": {"cells": [
                         {"id": "u1", "covers": [{"line": 1}], "text": "一"},
                         {"id": "u2", "covers": [{"line": 2}], "text": "二"}]}}})
    check("登记 t7", st == 201)
    st, body = c2.call("POST", "/shows/t7/errata",
                       {"range": {"from": 1, "to": 2},
                        "screens": {"main": {"cells": [
                            {"id": "v1", "covers": [{"line": 1}], "text": "一改"}]}}})
    check("未刊句被整段裁撤时给出 uncovered 提示",
          st == 201 and body["screens"]["main"]["uncovered"] == [[2, 1]], body)


# 供 T3b 重启使用的进程句柄槽
g_current_proc = [None]


def main_wrapper():
    data_dir = tempfile.mkdtemp(prefix="subtitle-verify-")
    port = free_port()
    proc = start_server(port, data_dir)
    g_current_proc[0] = proc
    code = 1
    try:
        run_checks(port, data_dir)
        print()
        if FAILURES:
            print("验证失败 %d/%d：%s" % (len(FAILURES), CHECKS[0], FAILURES))
            code = 1
        else:
            print("全部 %d 项检查通过。" % CHECKS[0])
            code = 0
    finally:
        if g_current_proc[0] is not None:
            stop_server(g_current_proc[0])
    return code


if __name__ == "__main__":
    sys.exit(main_wrapper())
