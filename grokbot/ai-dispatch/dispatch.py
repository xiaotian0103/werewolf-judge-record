#!/usr/bin/env python3
"""ai-dispatch: 把重活从 Grok Bot 派给 Codex(GPT) / Claude Code / Gemini CLI。

每个任务有编号、状态和产物(~/.ai-dispatch/tasks/<ID>/)。首选模型额度用完、
没登录或报错时自动换下一家。跑完后只把 {id, owner, state, provider, exit_code}
POST 给 Webhook 叫醒 Bot——任务内容不出本机。磁盘上的状态才是准的，通知丢了
用 `pending` 补报，不要重跑。

只用 Python 标准库(3.8+)。用法见上一级目录的 README.md，或 `dispatch.py -h`。
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("AI_DISPATCH_HOME", Path.home() / ".ai-dispatch"))
TASKS = HOME / "tasks"
HERE = Path(__file__).resolve().parent

# 输出里出现这些字样，说明这一家现在用不了(额度/限流/没登录)，换下一家。
UNAVAILABLE = re.compile(
    r"rate.?limit|usage limit|quota|too many requests|\b429\b|insufficient|"
    r"not logged in|please (log|sign) ?in|unauthori[sz]ed|\b401\b|credit balance|"
    r"额度|限流|未登录|请先登录",
    re.I,
)
DONE_STATES = ("succeeded", "failed", "cancelled")


def load_config():
    for p in (HOME / "config.json", HERE / "config.example.json"):
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    sys.exit("找不到 config.json：把 config.example.json 复制到 %s/config.json" % HOME)


def tdir(tid):
    d = TASKS / tid
    if not d.is_dir():
        sys.exit("没有这个任务：%s" % tid)
    return d


def read_task(tid):
    return json.loads((tdir(tid) / "task.json").read_text(encoding="utf-8"))


def write_task(task):
    f = TASKS / task["id"] / "task.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(task, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)  # 原子替换，别人读到的永远是完整文件


def all_tasks():
    if not TASKS.is_dir():
        return []
    return [read_task(d.name) for d in sorted(TASKS.iterdir()) if (d / "task.json").exists()]


def new_task_dir():
    TASKS.mkdir(parents=True, exist_ok=True)
    n = len(list(TASKS.iterdir())) + 1
    while True:  # mkdir 是原子的：两个 Bot 同时派活也不会拿到同一个编号
        tid = "T%04d" % n
        try:
            (TASKS / tid).mkdir()
            return tid
        except FileExistsError:
            n += 1


def resolve_chain(cfg, kind, to, exclude):
    routes = cfg["routes"]
    chain = list(routes.get(kind) or routes["default"])
    if to:
        if to not in cfg["providers"]:
            sys.exit("未知模型：%s（可选：%s）" % (to, "、".join(cfg["providers"])))
        chain = [to] + [p for p in chain if p != to]
    chain = [p for p in chain if p not in exclude]
    if not chain:
        sys.exit("排除之后没有可用的模型了")
    return chain


def cmd_run(a):
    cfg = load_config()
    if a.prompt_file:
        prompt = Path(a.prompt_file).read_text(encoding="utf-8")
    elif a.prompt:
        prompt = a.prompt
    else:
        prompt = sys.stdin.read()
    if not prompt.strip():
        sys.exit("任务说明是空的")
    if prompt.startswith("-"):  # 别让 CLI 把任务说明当成它自己的参数
        prompt = "\n" + prompt
    chain = resolve_chain(cfg, a.kind, a.to, a.exclude or [])
    cwd = str(Path(a.cwd).resolve()) if a.cwd else str(Path.cwd())
    owner = a.owner or os.environ.get("AI_DISPATCH_OWNER")
    if not owner:
        print("提醒：没有 --owner，多个 Bot 共用时会分不清是谁派的活", file=sys.stderr)
    tid = new_task_dir()
    (TASKS / tid / "prompt.md").write_text(prompt, encoding="utf-8")
    write_task({
        "id": tid, "title": a.title, "kind": a.kind, "owner": owner, "cwd": cwd,
        "chain": chain, "state": "queued", "provider": None, "exit_code": None,
        "attempts": [], "acked": False, "created": time.time(), "finished": None,
        "pid": None,
    })
    log = open(TASKS / tid / "log.txt", "ab")
    subprocess.Popen(  # 脱离当前会话：Bot 这一轮对话结束了，活照样跑
        [sys.executable, str(Path(__file__).resolve()), "_work", tid],
        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
    )
    print(tid)
    if a.wait:
        while read_task(tid)["state"] not in DONE_STATES:
            time.sleep(1)
        t = read_task(tid)
        print("%s %s via %s" % (tid, t["state"], t["provider"]))
        sys.exit(0 if t["state"] == "succeeded" else 1)


def notify(cfg, task):
    hook = cfg.get("webhook") or {}
    url = os.environ.get(hook.get("url_env", "AI_DISPATCH_NOTIFY_URL"))
    if not url:
        return "未配置"
    body = json.dumps({
        "source": "ai-dispatch", "id": task["id"], "owner": task["owner"],
        "state": task["state"], "provider": task["provider"],
        "exit_code": task["exit_code"],
    }).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    secret = os.environ.get(hook.get("secret_env", "AI_DISPATCH_NOTIFY_SECRET"))
    if secret:
        req.add_header("Authorization", "Bearer " + secret)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return "已发送 HTTP %s" % r.status
    except Exception as e:  # 通知失败不改变任务结果，靠 pending 补报
        return "发送失败：%s" % e


def cmd_work(a):
    cfg = load_config()
    task = read_task(a.id)
    d = TASKS / a.id
    prompt = (d / "prompt.md").read_text(encoding="utf-8")
    task.update(state="running", pid=os.getpid())
    write_task(task)

    def on_term(*_):
        t = read_task(a.id)
        t.update(state="cancelled", finished=time.time())
        write_task(t)
        os._exit(130)
    signal.signal(signal.SIGTERM, on_term)

    for name in task["chain"]:
        p = cfg["providers"][name]
        argv = [prompt if x == "{prompt}" else x for x in p["cmd"]]
        att = {"provider": name, "started": time.time()}
        if not shutil.which(argv[0]):
            att.update(exit_code=None, reason="没安装：找不到命令 %s" % argv[0])
        else:
            try:
                r = subprocess.run(argv, cwd=task["cwd"], stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True,
                                   timeout=p.get("timeout", 3600))
                (d / ("attempt-%s.log" % name)).write_text(
                    "$ %s ...\n[exit %s]\n--- stdout ---\n%s\n--- stderr ---\n%s"
                    % (" ".join(argv[:2]), r.returncode, r.stdout, r.stderr),
                    encoding="utf-8")
                att["exit_code"] = r.returncode
                if r.returncode == 0 and r.stdout.strip():
                    (d / "result.md").write_text(r.stdout, encoding="utf-8")
                    att["reason"] = "ok"
                elif UNAVAILABLE.search(r.stdout + r.stderr):
                    att["reason"] = "额度用完/限流/未登录"
                elif r.returncode == 0:
                    att["reason"] = "退出码 0 但没有输出"
                else:
                    att["reason"] = "报错退出"
            except subprocess.TimeoutExpired:
                att.update(exit_code=None, reason="超时 %ss" % p.get("timeout", 3600))
        att["ended"] = time.time()
        task["attempts"].append(att)
        task.update(provider=name, exit_code=att["exit_code"])
        write_task(task)
        if att["reason"] == "ok":
            task["state"] = "succeeded"
            break
    else:
        task["state"] = "failed"
    task["finished"] = time.time()
    write_task(task)
    task["notify"] = notify(cfg, task)
    write_task(task)


def fmt(t):
    used = "→".join(x["provider"] for x in t["attempts"]) or "-"
    flag = "" if t["acked"] or t["state"] not in DONE_STATES else " [未汇报]"
    return "%s  %-9s  %-8s  %-18s  %s%s" % (
        t["id"], t["state"], t["kind"], used, t["title"], flag)


def cmd_list(a):
    for t in all_tasks():
        if a.owner and t["owner"] != a.owner:
            continue
        if a.pending and (t["acked"] or t["state"] not in DONE_STATES):
            continue
        print(fmt(t))


def cmd_status(a):
    t = read_task(a.id)
    print(fmt(t))
    for x in t["attempts"]:
        print("  - %s: %s (exit %s, %.0fs)" % (
            x["provider"], x["reason"], x["exit_code"], x["ended"] - x["started"]))
    print("  目录: %s" % (TASKS / a.id))
    if t.get("notify"):
        print("  通知: %s" % t["notify"])


def cmd_result(a):
    f = tdir(a.id) / "result.md"
    if not f.exists():
        sys.exit("%s 还没有结果（状态：%s）" % (a.id, read_task(a.id)["state"]))
    sys.stdout.write(f.read_text(encoding="utf-8"))


def cmd_ack(a):
    t = read_task(a.id)
    if a.owner and t["owner"] != a.owner:
        sys.exit("%s 是 %s 派的，不是 %s 的活" % (a.id, t["owner"], a.owner))
    if t["state"] not in DONE_STATES:
        sys.exit("%s 还没跑完（%s），不能标已汇报" % (a.id, t["state"]))
    t["acked"] = True
    write_task(t)
    print("%s 已标记为已汇报" % a.id)


def cmd_cancel(a):
    t = read_task(a.id)
    if t["state"] in DONE_STATES:
        sys.exit("%s 已经结束（%s）" % (a.id, t["state"]))
    try:
        os.killpg(t["pid"], signal.SIGTERM)  # 连同它起的 CLI 一起停
    except (ProcessLookupError, TypeError):
        t.update(state="cancelled", finished=time.time())
        write_task(t)
    print("%s 已取消" % a.id)


def cmd_usage(a):
    """各家实际干了多少活——看额度有没有真的分摊出去。"""
    wins, tries = {}, {}
    for t in all_tasks():
        for x in t["attempts"]:
            tries[x["provider"]] = tries.get(x["provider"], 0) + 1
            if x["reason"] == "ok":
                wins[x["provider"]] = wins.get(x["provider"], 0) + 1
    for p in sorted(tries):
        print("%-8s 完成 %d / 尝试 %d" % (p, wins.get(p, 0), tries[p]))


def cmd_doctor(a):
    cfg = load_config()
    ok = True
    for name, p in cfg["providers"].items():
        exe = shutil.which(p["cmd"][0])
        if not exe:
            ok = False
            print("%-8s ✗ 没安装（找不到 %s）" % (name, p["cmd"][0]))
            continue
        line = "已安装 %s" % exe
        if a.ping:  # 真的发一句话，验证登录和额度
            argv = ["只回复 OK 两个字母" if x == "{prompt}" else x for x in p["cmd"]]
            try:
                r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                   text=True, timeout=180)
                good = r.returncode == 0 and r.stdout.strip()
                line += "；实测%s" % ("通过" if good else "失败（exit %s）：%s" % (
                    r.returncode, (r.stderr or r.stdout).strip()[:120]))
                ok = ok and bool(good)
            except subprocess.TimeoutExpired:
                ok = False
                line += "；实测超时"
        print("%-8s %s %s" % (name, "✓" if "失败" not in line and "超时" not in line else "✗", line))
    hook = cfg.get("webhook") or {}
    print("webhook  %s" % ("已配置" if os.environ.get(
        hook.get("url_env", "AI_DISPATCH_NOTIFY_URL")) else "未配置（跑完不会叫醒 Bot）"))
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description="把活派给 Codex / Claude Code / Gemini CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="派一个任务（后台跑，立刻返回编号）")
    r.add_argument("--kind", default="default", help="任务类型，决定先找哪家，见 config 的 routes")
    r.add_argument("--to", help="指定先用哪家（其余仍作兜底）")
    r.add_argument("--exclude", action="append", help="排除某家，例如审片时排除写稿的那家")
    r.add_argument("--title", required=True)
    r.add_argument("--prompt")
    r.add_argument("--prompt-file")
    r.add_argument("--cwd", help="CLI 的工作目录，默认当前目录")
    r.add_argument("--owner", help="派活的 Bot 名，默认读 AI_DISPATCH_OWNER")
    r.add_argument("--wait", action="store_true", help="等到跑完再返回")
    r.set_defaults(fn=cmd_run)

    w = sub.add_parser("_work")
    w.add_argument("id")
    w.set_defaults(fn=cmd_work)

    for name, fn, hlp in (("status", cmd_status, "看一个任务的状态和每次尝试"),
                          ("result", cmd_result, "打印结果"),
                          ("cancel", cmd_cancel, "取消")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("id")
        s.set_defaults(fn=fn)

    k = sub.add_parser("ack", help="核查并汇报过了，标记已汇报")
    k.add_argument("id")
    k.add_argument("--owner")
    k.set_defaults(fn=cmd_ack)

    for name, pend in (("list", False), ("pending", True)):
        s = sub.add_parser(name, help="已跑完但还没汇报的任务" if pend else "全部任务")
        s.add_argument("--owner")
        s.set_defaults(fn=cmd_list, pending=pend)

    sub.add_parser("usage", help="各家分摊了多少活").set_defaults(fn=cmd_usage)
    d = sub.add_parser("doctor", help="检查三家 CLI 装没装；--ping 实测登录")
    d.add_argument("--ping", action="store_true")
    d.set_defaults(fn=cmd_doctor)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
