"""ActivePieces mini 单元测试：拓扑、组件、条件、审批、失败、日志。

运行：python -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.approval import ApprovalNode, ApprovalStatus  # noqa: E402
from src.cli import build_flow  # noqa: E402
from src.conditions import ConditionEvaluator, get_path  # noqa: E402
from src.engine import Flow, FlowEngine, Node, NodeStatus  # noqa: E402
from src.pieces import CRMPiece, PieceRegistry, resolve_params  # noqa: E402


class TestFlowTopology(unittest.TestCase):
    def test_topological_order(self):
        flow, _ = build_flow()
        order = FlowEngine(flow).topological_order()
        self.assertEqual(order[0], "webhook")
        self.assertLess(order.index("ai"), order.index("check"))
        self.assertLess(order.index("crm"), order.index("approval"))
        self.assertLess(order.index("approval"), order.index("mail"))

    def test_cycle_detection(self):
        flow = Flow("环")
        flow.add_node(Node("a", "A", "action", "webhook"))
        flow.add_node(Node("b", "B", "action", "sheet"))
        flow.link("a", "b")
        flow.link("b", "a")
        with self.assertRaisesRegex(ValueError, "循环依赖"):
            FlowEngine(flow).topological_order()

    def test_duplicate_node(self):
        flow = Flow("重复")
        flow.add_node(Node("a", "A", "action", "webhook"))
        with self.assertRaises(ValueError):
            flow.add_node(Node("a", "B", "action", "sheet"))


class TestPieces(unittest.TestCase):
    def test_registry_execute(self):
        registry = PieceRegistry()
        self.assertIn("crm", registry.names())
        out = registry.get("webhook").execute({"payload": {"name": "李四"}}, {})
        self.assertTrue(out["received"])
        self.assertEqual(out["lead"]["name"], "李四")

    def test_template_resolution(self):
        context = {"lead": {"email": "a@b.com"}}
        params = resolve_params({"email": "{{lead.email}}", "subject": "固定"}, context)
        self.assertEqual(params, {"email": "a@b.com", "subject": "固定"})

    def test_unknown_piece(self):
        with self.assertRaises(KeyError):
            PieceRegistry().get("not_exist")

    def test_path_lookup(self):
        self.assertEqual(get_path({"a": {"b": 1}}, "a.b"), 1)
        self.assertIsNone(get_path({"a": 1}, "a.b.c"))


class TestConditions(unittest.TestCase):
    def setUp(self):
        self.e = ConditionEvaluator()
        self.ctx = {"score": 90, "category": "高价值", "tags": ["vip", "企业版"],
                    "lead": {"name": "张伟"}}

    def test_comparison(self):
        self.assertTrue(self.e.evaluate("score >= 80", self.ctx))
        self.assertFalse(self.e.evaluate("score < 80", self.ctx))

    def test_logic_combination(self):
        self.assertTrue(self.e.evaluate('score >= 80 or category == "低价值"', self.ctx))
        self.assertFalse(self.e.evaluate('score >= 80 and category == "低价值"', self.ctx))
        self.assertTrue(self.e.evaluate('not category == "低价值"', self.ctx))

    def test_contains_and_path(self):
        self.assertTrue(self.e.evaluate("tags contains vip", self.ctx))
        self.assertTrue(self.e.evaluate('lead.name == "张伟"', self.ctx))

    def test_invalid_expression(self):
        with self.assertRaises(ValueError):
            self.e.evaluate("score ??? 90", self.ctx)


class TestExecution(unittest.TestCase):
    def test_linear_execution(self):
        flow = Flow("线性")
        flow.add_node(Node("trigger", "入口", "trigger", "webhook",
                           {"payload": {"name": "王五"}}))
        flow.add_node(Node("crm", "写CRM", "action", "crm",
                           {"email": "wangwu@example.com", "name": "{{lead.name}}"}))
        flow.link("trigger", "crm")
        result = FlowEngine(flow).execute()
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["context"]["crm"]["name"], "王五")
        self.assertEqual([r.status for r in result["log"].records],
                         [NodeStatus.SUCCESS, NodeStatus.SUCCESS])

    def test_condition_branch_and_skip(self):
        flow, registry = build_flow()
        engine = FlowEngine(flow, registry)
        engine.execute()
        final = engine.resume(True, "主管")
        self.assertEqual(final["status"], "success")
        self.assertEqual(engine.log.get("archive").status, NodeStatus.SKIPPED)
        self.assertEqual(engine.log.get("crm").status, NodeStatus.SUCCESS)
        self.assertEqual(engine.log.get("mail").status, NodeStatus.SUCCESS)
        self.assertEqual(len(registry.get("gmail").outbox), 1)
        self.assertEqual(registry.get("sheet").rows, [])

    def test_approval_suspend_and_resume(self):
        flow, _ = build_flow()
        engine = FlowEngine(flow)
        first = engine.execute()
        self.assertEqual(first["status"], "waiting_approval")
        self.assertEqual(first["node_id"], "approval")
        self.assertEqual(engine.approval.status("approval"), ApprovalStatus.PENDING)
        self.assertEqual(engine.log.get("crm").status, NodeStatus.SUCCESS)
        self.assertEqual(engine.log.get("mail").status, NodeStatus.SKIPPED)
        final = engine.resume(True, "主管", "同意")
        self.assertEqual(final["status"], "success")
        self.assertEqual(engine.approval.status("approval"), ApprovalStatus.APPROVED)
        self.assertEqual(engine.log.get("mail").status, NodeStatus.SUCCESS)

    def test_approval_reject(self):
        flow, registry = build_flow()
        engine = FlowEngine(flow, registry)
        engine.execute()
        final = engine.resume(False, "主管", "预算存疑")
        self.assertEqual(final["status"], "success")
        self.assertEqual(engine.log.get("approval").status, NodeStatus.REJECTED)
        self.assertEqual(engine.log.get("mail").status, NodeStatus.SKIPPED)
        self.assertEqual(registry.get("gmail").outbox, [])

    def test_resume_without_pending(self):
        engine = FlowEngine(*build_flow())
        with self.assertRaises(RuntimeError):
            engine.resume(True)

    def test_failure_logging(self):
        flow = Flow("失败")
        flow.add_node(Node("a", "入口", "trigger", "webhook", {"payload": {}}))
        flow.add_node(Node("b", "坏节点", "action", "crm", {"fail": "接口超时"}))
        flow.add_node(Node("c", "后续", "action", "gmail"))
        flow.link("a", "b")
        flow.link("b", "c")
        engine = FlowEngine(flow)
        result = engine.execute()
        self.assertEqual(result["status"], "failed")
        record = engine.log.get("b")
        self.assertEqual(record.status, NodeStatus.FAILED)
        self.assertIn("RuntimeError", record.error)
        self.assertIn("接口超时", record.error)
        self.assertEqual(record.input["fail"], "接口超时")
        self.assertEqual(engine.log.get("c").status, NodeStatus.SKIPPED)

    def test_log_summary(self):
        flow, _ = build_flow()
        engine = FlowEngine(flow)
        engine.execute()
        engine.resume(True, "主管")
        summary = engine.log.summary()
        self.assertEqual(summary["total"], 7)
        self.assertEqual(summary["counts"]["SUCCESS"], 6)
        self.assertEqual(summary["counts"]["SKIPPED"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertIn("主管确认", engine.log.table())


if __name__ == "__main__":
    unittest.main()
