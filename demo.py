#!/usr/bin/env python3
"""演示脚本：实际启动服务并通过 HTTP 走一遍指定场景。

场景：主屏已确认旧 A，手持屏关于 A 的回报在途；勘误把 A+B 合译一格、
C 独立。主屏须要求 B 的衔接；手持屏在结果未明时不得首刊合译格；
C 在两屏仍能继续；有确定回报后续接原案；最后重启服务，取回同一勘误
的播放计划与片段出处。
"""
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
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/health" % port,
                                        timeout=1) as resp:
                if resp.status == 200:
                    return proc
        except Exception:
            time.sleep(0.05)
    proc.kill()
    raise RuntimeError("服务未能启动")


def stop_server(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def show(title):
    print()
    print("=" * 68)
    print(title)
    print("=" * 68)


def dump(label, obj, keys=None):
    if keys is not None and isinstance(obj, dict):
        obj = {k: obj.get(k) for k in keys}
    print("%s: %s" % (label, json.dumps(obj, ensure_ascii=False)))


def main():
    data_dir = tempfile.mkdtemp(prefix="subtitle-demo-")
    port = free_port()
    proc = start_server(port, data_dir)
    print("服务已启动：http://127.0.0.1:%d（数据目录 %s）" % (port, data_dir))
    c = Client(port)
    try:
        show("[1] 登记：同一场两版译文（主屏 main / 手持对词屏 handheld）")
        st, body = c.call("POST", "/shows", {
            "show": "demo",
            "lines": [{"text": "A 月上柳梢头"},
                      {"text": "B 人约黄昏后"},
                      {"text": "C 灯火阑珊处"}],
            "screens": {
                "main": {"cells": [
                    {"id": "mA", "covers": [{"line": 1}], "text": "主屏·A"},
                    {"id": "mB", "covers": [{"line": 2}], "text": "主屏·B"},
                    {"id": "mC", "covers": [{"line": 3}], "text": "主屏·C"}]},
                "handheld": {"cells": [
                    {"id": "hA", "covers": [{"line": 1}], "text": "手持·A"},
                    {"id": "hB", "covers": [{"line": 2}], "text": "手持·B"},
                    {"id": "hC", "covers": [{"line": 3}], "text": "手持·C"}]}}})
        dump("登记结果", body)

        show("[2] 主屏取下一格 → 旧 A；主屏回报确认 A 已实显")
        st, body = c.call("POST", "/shows/demo/screens/main/next")
        dump("主屏刊出", [g["id"] for g in body["served"]])
        st, body = c.call("POST", "/shows/demo/reports",
                          {"screen": "main", "seq": 1, "upto": 1,
                           "known_served": 1})
        dump("主屏实显回报", body, ["applied", "position"])

        show("[3] 手持屏取下一格 → 旧 A（回报在途，实显未核准）")
        st, body = c.call("POST", "/shows/demo/screens/handheld/next")
        dump("手持屏刊出", [g["id"] for g in body["served"]])
        print("（手持屏关于 A 的回报在途，服务不得假设已播或未播）")

        show("[4] 编辑提交勘误 e1：A+B 合译一格，C 独立（两屏同范围生效）")
        st, body = c.call("POST", "/shows/demo/errata", {
            "errata_id": "e1", "range": {"from": 1, "to": 3},
            "screens": {
                "main": {"cells": [
                    {"id": "mAB", "covers": [{"line": 1}, {"line": 2}],
                     "text": "主屏·AB合译"},
                    {"id": "mC2", "covers": [{"line": 3}], "text": "主屏·C"}]},
                "handheld": {"cells": [
                    {"id": "hAB", "covers": [{"line": 1}, {"line": 2}],
                     "text": "手持·AB合译"},
                    {"id": "hC2", "covers": [{"line": 3}], "text": "手持·C"}]}}})
        mv, hv = body["screens"]["main"], body["screens"]["handheld"]
        dump("主屏·保留的已实显旧格", mv["kept_displayed"])
        dump("主屏·需要衔接", mv["bridge_required"])
        dump("手持屏·刊出未核准旧格", hv["served_unverified"])
        dump("手持屏·暂缓", hv["held"])

        show("[5] 主屏取下一格：C 继续刊出；服务提出 B 的衔接需求（屏别+唱句）")
        st, body = c.call("POST", "/shows/demo/screens/main/next")
        dump("主屏刊出", [g["id"] for g in body["served"]])
        dump("主屏·需要衔接", body["bridge_required"])

        show("[6] 手持屏取下一格：结果未明不首刊合译格，C 继续刊出")
        st, body = c.call("POST", "/shows/demo/screens/handheld/next")
        dump("手持屏刊出", [g["id"] for g in body["served"]])
        dump("手持屏·暂缓", body["held"])

        show("[7] 编辑为主屏边界补交独立、注明来历的衔接格 → 主屏刊出 B")
        st, body = c.call("POST", "/shows/demo/errata/e1/bridges", {
            "screen": "main",
            "cells": [{"id": "mB-bridge", "covers": [{"line": 2}],
                       "text": "主屏·B（衔接）",
                       "source": "mAB",
                       "note": "出自勘误 e1 合译格 mAB；A 已实显，B 以独立衔接格补刊"}]})
        dump("衔接格受理", body, ["bridges", "bridge_required"])
        st, body = c.call("POST", "/shows/demo/screens/main/next")
        dump("主屏刊出", [(g["id"], g["origin"]) for g in body["served"]])

        show("[8] 手持屏在途回报到达：upto=0（A 未播），歧义解除")
        st, body = c.call("POST", "/shows/demo/reports",
                          {"screen": "handheld", "seq": 1, "upto": 0,
                           "known_served": 1})
        dump("手持屏实显回报", body, ["applied", "position"])
        st, body = c.call("POST", "/shows/demo/reports",
                          {"screen": "handheld", "seq": 1, "upto": 0,
                           "known_served": 1})
        dump("同一回报重到（幂等忽略）", body, ["applied", "duplicate"])

        show("[9] 有确定回报后续接原案：手持屏首刊合译格 hAB")
        st, body = c.call("POST", "/shows/demo/screens/handheld/next")
        dump("手持屏刊出", [g["id"] for g in body["served"]])
        st, body = c.call("POST", "/shows/demo/reports",
                          {"screen": "main", "seq": 2, "upto": 3,
                           "known_served": 3})
        dump("主屏回报推进", body, ["applied", "position"])

        show("[10] 取回勘误 e1 的播放计划与片段出处")
        st, before = c.call("GET", "/shows/demo/errata/e1")
        for sname, view in before["screens"].items():
            print("  屏 %s 片段出处：" % sname)
            for f in view["fragments"]:
                origin = f["origin"] or {}
                print("    句%d 状态=%-9s 出处=%s"
                      % (f["line"], f["status"],
                         json.dumps(origin, ensure_ascii=False)))

        show("[11] 重启服务（同一数据目录），同一勘误的计划与出处保持一致")
        stop_server(proc)
        port2 = free_port()
        proc = start_server(port2, data_dir)
        c = Client(port2)
        print("服务已重启：http://127.0.0.1:%d" % port2)
        st, after = c.call("GET", "/shows/demo/errata/e1")
        same = (json.dumps(before, sort_keys=True, ensure_ascii=False)
                == json.dumps(after, sort_keys=True, ensure_ascii=False))
        dump("重启前后勘误视图一致", same)
        if not same:
            print("演示失败：重启后计划不一致")
            return 1
        print()
        print("演示完成。")
        return 0
    finally:
        stop_server(proc)


if __name__ == "__main__":
    sys.exit(main())
