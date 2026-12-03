"""CLI 演示入口：搭建「新线索 → AI 分类 → 更新 CRM → 发通知」流程并执行。

用法：
  python -m src.cli demo     # 完整演示：分支 + 审批挂起/恢复 + 日志
  python -m src.cli graph    # 只看拓扑排序结果
  python -m src.cli fail     # 演示节点失败与日志细化
"""

from __future__ import annotations

import sys

from .approval import ApprovalNode
from .conditions import ConditionEvaluator
from .engine import Flow, FlowEngine, Node
from .pieces import PieceRegistry


LEAD = {
    "name": "张伟",
    "email": "zhangwei@example.com",
    "company": "锐思科技",
    "description": "想采购企业版 200 个席位，本周内签约，预算充足",
    "source": "官网表单",
}


def build_flow() -> tuple[Flow, PieceRegistry]:
    """搭建演示流程：高价值线索走 CRM + 审批 + 邮件，低价值线索归档。"""
    flow = Flow("新线索自动跟进")
    registry = PieceRegistry()

    flow.add_node(Node("webhook", "新线索", "trigger", "webhook", {"payload": LEAD}))
    flow.add_node(Node("ai", "AI分类", "action", "ai_classify",
                       {"text": "{{lead.description}}"}))
    flow.add_node(Node("check", "价值判断", "condition",
                       params={"expression": 'score >= 80 or category == "高价值"'}))
    flow.add_node(Node("crm", "更新CRM", "action", "crm",
                       {"email": "{{lead.email}}", "name": "{{lead.name}}", "stage": "qualified"}))
    flow.add_node(Node("approval", "主管确认", "approval",
                       params={"hint": "高价值线索通知前需主管确认"}))
    flow.add_node(Node("mail", "发通知", "action", "gmail",
                       {"to": "sales@example.com", "subject": "高价值线索提醒",
                        "body": "请及时跟进来自官网的高价值线索"}))
    flow.add_node(Node("archive", "低价值归档", "action", "sheet",
                       {"row": {"company": "锐思科技", "source": "官网表单"}}))

    flow.link("webhook", "ai")
    flow.link("ai", "check")
    flow.link("check", "crm", "true")
    flow.link("check", "archive", "false")
    flow.link("crm", "approval")
    flow.link("approval", "mail")
    return flow, registry


def demo() -> None:
    print("=" * 72)
    print("ActivePieces mini - 可视化 AI 工作流自动化核心演示")
    print("=" * 72)

    flow, registry = build_flow()
    engine = FlowEngine(flow, registry, ConditionEvaluator(), ApprovalNode())

    print("\n[1] 流程拓扑（DAG 拓扑排序）")
    print("  " + " → ".join(engine.topological_order()))

    print("\n[2] 开始执行：新线索进入流程")
    result = engine.execute()
    print(f"  执行状态: {result['status']}")
    print("  节点日志（挂起时）:")
    print(_indent(engine.log.table()))

    print("\n[3] 审批挂起 → 主管确认 → 恢复执行")
    pending = engine.approval.pending()
    print(f"  待审批节点: {[r.node_id for r in pending]}")
    print(f"  审批请求内容: {pending[0].payload if pending else '无'}")
    final = engine.resume(True, approver="销售主管", note="已核实预算，立即跟进")
    print(f"  恢复后状态: {final['status']}")
    print("  最终节点日志:")
    print(_indent(engine.log.table()))

    print("\n[4] 外部系统落库结果")
    crm = registry.get("crm")
    mail = registry.get("gmail")
    sheet = registry.get("sheet")
    print(f"  CRM 线索: {list(crm.leads.values())}")
    print(f"  发件箱: {len(mail.outbox)} 封 → {mail.outbox[0]['subject']}")
    print(f"  归档表: {sheet.rows} （false 分支未命中，应为 0 行）")
    print(f"\n  日志统计: {engine.log.summary()}")


def graph() -> None:
    flow, _ = build_flow()
    engine = FlowEngine(flow)
    print("流程名称:", flow.name)
    print("节点数:", len(flow.nodes))
    print("拓扑顺序:", " → ".join(engine.topological_order()))
    for node in flow.nodes.values():
        targets = ", ".join(f"{label}:{target}" for label, target in node.outputs) or "-"
        print(f"  {node.id:<10} [{node.kind:<9}] → {targets}")


def fail() -> None:
    """演示失败处理：CRM 节点模拟超时，日志保留异常类型与原始输入。"""
    flow = Flow("失败演示")
    flow.add_node(Node("webhook", "新线索", "trigger", "webhook", {"payload": LEAD}))
    flow.add_node(Node("crm", "更新CRM", "action", "crm",
                       {"email": "{{lead.email}}", "fail": "CRM 接口超时"}))
    flow.add_node(Node("mail", "发通知", "action", "gmail", {"subject": "不应发送"}))
    flow.link("webhook", "crm")
    flow.link("crm", "mail")

    engine = FlowEngine(flow)
    result = engine.execute()
    print("失败演示结果:", result["status"], "|", result.get("error", ""))
    print(engine.log.table())
    print("日志统计:", engine.log.summary())


def _indent(text: str, spaces: int = 2) -> str:
    pad = " " * spaces
    return "\n".join(pad + line for line in text.splitlines())


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "demo"
    if cmd == "demo":
        demo()
    elif cmd == "graph":
        graph()
    elif cmd == "fail":
        fail()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
