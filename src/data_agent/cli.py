"""命令行入口:demo 问答 / eval 回归 / 列指标。

用法:
    data-agent ask "各大区的GMV"            # 单次问答
    data-agent ask "各大区的GMV" --role analyst --attr region=EU
    data-agent eval                          # 跑 example eval set,输出 EX
    data-agent metrics                       # 列出语义层 metric
    data-agent repl                          # 交互式
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from data_agent.agent.graph import build_agent
from data_agent.config import Settings
from data_agent.eval.harness import EvalHarness
from data_agent.execution.seed import build_demo_warehouse
from data_agent.governance.rbac import AccessPolicy
from data_agent.types import UserContext


def _parse_attrs(items: list[str]) -> dict:
    out = {}
    for it in items or []:
        if "=" in it:
            k, v = it.split("=", 1)
            out[k] = v
    return out


def _build(settings: Settings, use_llm: bool):
    wh = build_demo_warehouse(settings.duckdb_path)
    policy_path = Settings().mdl_path.parent.parent / "governance" / "access_policy.yaml"
    policy = AccessPolicy.from_file(policy_path) if policy_path.exists() else AccessPolicy()
    agent = build_agent(wh, settings=settings, policy=policy, use_llm=use_llm)
    return wh, agent


def cmd_ask(args) -> int:
    settings = Settings.from_env()
    _, agent = _build(settings, use_llm=not args.no_llm)
    user = UserContext(
        user_id=args.user, roles=[args.role], attributes=_parse_attrs(args.attr)
    )
    state = agent.run(args.question, user)
    print(f"[trace {state.trace_id}] intent={state.intent} route="
          f"{state.generated.route if state.generated else '-'} repair={state.repair_count}")
    if state.clarification:
        print("\n需要澄清:\n" + state.clarification)
        return 0
    if state.generated and state.generated.compiled_sql:
        print("\n--- 编译/执行 SQL ---\n" + state.generated.compiled_sql)
    print("\n--- 回答 ---\n" + (state.answer or "(无)"))
    return 0


def cmd_eval(args) -> int:
    settings = Settings.from_env()
    wh, agent = _build(settings, use_llm=not args.no_llm)
    harness = EvalHarness(agent, wh)
    path = Path(args.path) if args.path else (settings.mdl_path.parent.parent / "eval" / "eval_set.json")
    report = harness.run_file(path)
    print(report.summary())
    return 0 if report.execution_accuracy >= args.threshold else 1


def cmd_metrics(args) -> int:
    settings = Settings.from_env()
    _, agent = _build(settings, use_llm=False)
    for m in agent.ctx.semantic.list_metrics():
        print(f"- {m['name']:<14} {m['display_name']}")
        print(f"    {m['description'] or ''}")
        print(f"    维度: {', '.join(m['dimensions'])}")
    return 0


def cmd_repl(args) -> int:
    settings = Settings.from_env()
    _, agent = _build(settings, use_llm=not args.no_llm)
    user = UserContext(user_id=args.user, roles=[args.role], attributes=_parse_attrs(args.attr))
    print("数仓 Data Agent (输入 exit 退出)")
    while True:
        try:
            q = input("\n问> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q in ("exit", "quit", ""):
            break
        st = agent.run(q, user)
        if st.clarification:
            print(st.clarification)
        else:
            print(st.answer or "(无)")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="data-agent", description="数仓分析型 Data Agent (PoC)")
    p.add_argument("--no-llm", action="store_true", help="强制用确定性 heuristics(默认有 key 才用 LLM)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("ask", help="单次问答")
    pa.add_argument("question")
    pa.add_argument("--user", default="cli_user")
    pa.add_argument("--role", default="admin")
    pa.add_argument("--attr", action="append", default=[], help="ABAC 属性 key=value")
    pa.set_defaults(func=cmd_ask)

    pe = sub.add_parser("eval", help="跑 eval 回归")
    pe.add_argument("--path", default=None)
    pe.add_argument("--threshold", type=float, default=0.8)
    pe.set_defaults(func=cmd_eval)

    pm = sub.add_parser("metrics", help="列出语义层 metric")
    pm.set_defaults(func=cmd_metrics)

    pr = sub.add_parser("repl", help="交互式问答")
    pr.add_argument("--user", default="cli_user")
    pr.add_argument("--role", default="admin")
    pr.add_argument("--attr", action="append", default=[])
    pr.set_defaults(func=cmd_repl)

    args = p.parse_args(argv)
    # 顶层 --no-llm 透传
    if not hasattr(args, "no_llm"):
        args.no_llm = False
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
