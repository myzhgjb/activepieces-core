"""DAG 工作流引擎：按依赖拓扑顺序执行节点。

节点类型：
  trigger   触发器（流程入口）
  action    动作节点（调用 Piece）
  condition 条件节点（按表达式选择 true/false 分支）
  approval  审批节点（挂起等待人工确认）

设计要点：
  - Flow 只描述图，FlowEngine 负责调度；两者解耦，便于单独测试。
  - 拓扑排序用 Kahn 算法，存在环时直接报错。
  - 条件未命中的分支、失败节点 downstream 一律标记 SKIPPED，日志完整可审计。
  - 审批挂起时把执行现场（顺序、上下文、可达集、游标）存入 _state，resume 后继续。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum

from .approval import ApprovalNode
from .conditions import ConditionEvaluator
from .pieces import PieceRegistry, resolve_params


class NodeStatus(str, Enum):
    """节点运行状态。"""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    REJECTED = "REJECTED"


@dataclass
class Node:
    """流程中的节点定义。"""

    id: str
    name: str
    kind: str
    piece: str = ""
    params: dict = field(default_factory=dict)
    outputs: list[tuple[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind not in {"trigger", "action", "condition", "approval"}:
            raise ValueError(f"未知节点类型: {self.kind}")


@dataclass
class NodeRecord:
    """逐节点执行日志：输入、输出、状态与错误详情。"""

    node_id: str
    name: str
    kind: str
    status: NodeStatus
    input: dict = field(default_factory=dict)
    output: dict = field(default_factory=dict)
    error: str = ""
    duration_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "node_id": self.node_id,
            "name": self.name,
            "kind": self.kind,
            "status": self.status.value,
            "input": self.input,
            "output": self.output,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 3),
        }


class ExecutionLog:
    """执行日志集合，支持按节点查询与统计。"""

    def __init__(self) -> None:
        self.records: list[NodeRecord] = []

    def add(self, record: NodeRecord) -> None:
        # 同一节点只允许一条终态记录，恢复执行时替换挂起记录
        for i, existing in enumerate(self.records):
            if existing.node_id == record.node_id:
                self.records[i] = record
                return
        self.records.append(record)

    def get(self, node_id: str) -> NodeRecord:
        for record in self.records:
            if record.node_id == node_id:
                return record
        raise KeyError(f"日志中无此节点: {node_id}")

    def get_or_none(self, node_id: str) -> NodeRecord | None:
        return next((r for r in self.records if r.node_id == node_id), None)

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.status.value] = counts.get(record.status.value, 0) + 1
        return {
            "total": len(self.records),
            "counts": counts,
            "failed": counts.get(NodeStatus.FAILED.value, 0),
            "skipped": counts.get(NodeStatus.SKIPPED.value, 0),
        }

    def table(self) -> str:
        """打印成对齐表格，供 CLI 与截图使用。"""
        lines = [
            f"{'节点':<12} {'类型':<10} {'状态':<18} {'耗时(ms)':>9}  说明",
            "-" * 78,
        ]
        for rec in self.records:
            detail = rec.error or _brief(rec.output) or _brief(rec.input)
            lines.append(
                f"{rec.name:<12} {rec.kind:<10} {rec.status.value:<18} "
                f"{rec.duration_ms:>9.3f}  {detail[:80]}"
            )
        return "\n".join(lines)


def _brief(value: dict) -> str:
    """日志表格里的精简摘要：最多展示两个字段，长值用省略号收尾。"""
    if not value:
        return ""
    parts = []
    for key, item in list(value.items())[:2]:
        text = str(item)
        parts.append(f"{key}={text[:24] + '…' if len(text) > 24 else text}")
    return ", ".join(parts) + ("…" if len(value) > 2 else "")


class Flow:
    """工作流定义：节点集合 + 带标签的边。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.nodes: dict[str, Node] = {}

    def add_node(self, node: Node) -> Node:
        if node.id in self.nodes:
            raise ValueError(f"节点 id 重复: {node.id}")
        self.nodes[node.id] = node
        return node

    def link(self, source: str, target: str, label: str = "next") -> None:
        """连边；condition 节点使用 true/false 标签，其余节点用 next。"""
        self._require(source)
        self._require(target)
        if source == target:
            raise ValueError(f"不允许自环: {source}")
        self.nodes[source].outputs.append((label, target))

    def _require(self, node_id: str) -> None:
        if node_id not in self.nodes:
            raise KeyError(f"节点不存在: {node_id}")

    def entry_points(self) -> list[str]:
        """入度为 0 的节点作为入口（保持注册顺序）。"""
        targets = {target for node in self.nodes.values() for _, target in node.outputs}
        return [nid for nid in self.nodes if nid not in targets]

    def validate(self) -> None:
        """静态校验：入口存在、边合法、条件节点必须有两条分支。"""
        if not self.nodes:
            raise ValueError("流程不能为空")
        if not self.entry_points():
            raise ValueError("流程没有入口节点（可能存在环）")
        for node in self.nodes.values():
            if node.kind == "condition":
                labels = {label for label, _ in node.outputs}
                if not {"true", "false"}.issubset(labels):
                    raise ValueError(f"条件节点 {node.id} 必须包含 true/false 两条分支")
            elif any(label != "next" for label, _ in node.outputs):
                raise ValueError(f"非条件节点 {node.id} 只能使用 next 边")


class FlowEngine:
    """执行引擎：拓扑调度、分支裁剪、审批挂起/恢复、失败处理。"""

    def __init__(
        self,
        flow: Flow,
        registry: PieceRegistry | None = None,
        evaluator: ConditionEvaluator | None = None,
        approval: ApprovalNode | None = None,
    ) -> None:
        self.flow = flow
        self.registry = registry or PieceRegistry()
        self.evaluator = evaluator or ConditionEvaluator()
        self.approval = approval or ApprovalNode()
        self.log = ExecutionLog()
        self._state: dict | None = None

    def topological_order(self) -> list[str]:
        """Kahn 拓扑排序，稳定按节点注册顺序出队。"""
        indegree = {nid: 0 for nid in self.flow.nodes}
        for node in self.flow.nodes.values():
            for _, target in node.outputs:
                indegree[target] += 1
        queue = [nid for nid, deg in indegree.items() if deg == 0]
        order: list[str] = []
        while queue:
            nid = queue.pop(0)
            order.append(nid)
            for _, target in self.flow.nodes[nid].outputs:
                indegree[target] -= 1
                if indegree[target] == 0:
                    queue.append(target)
        if len(order) != len(self.flow.nodes):
            raise ValueError("流程中存在循环依赖，无法拓扑排序")
        return order

    def execute(self, payload: dict | None = None) -> dict:
        """从入口开始执行；遇到审批返回 waiting_approval，等待 resume()。"""
        self.flow.validate()
        order = self.topological_order()
        self.log = ExecutionLog()
        self.approval.reset()
        self._state = None
        context = dict(payload or {})
        return self._run(0, order, context, set(self.flow.entry_points()))

    def resume(self, approved: bool, approver: str = "sales-manager", note: str = "") -> dict:
        """恢复挂起的审批节点；拒绝时后续节点全部 SKIPPED。"""
        if self._state is None:
            raise RuntimeError("当前没有挂起的审批流程")
        state = self._state
        node_id = state["node_id"]
        record = self.log.get(node_id)
        started = time.perf_counter() - record.duration_ms / 1000

        if approved:
            req = self.approval.approve(node_id, approver, note)
            self.log.add(
                NodeRecord(
                    node_id, record.name, record.kind, NodeStatus.SUCCESS,
                    input=record.input,
                    output={"approved": True, "approver": approver, "note": note},
                    duration_ms=(time.perf_counter() - started) * 1000,
                )
            )
        else:
            req = self.approval.reject(node_id, approver, note)
            self.log.add(
                NodeRecord(
                    node_id, record.name, record.kind, NodeStatus.REJECTED,
                    input=record.input,
                    output={"approved": False, "approver": approver, "note": note},
                    duration_ms=(time.perf_counter() - started) * 1000,
                )
            )

        context = state["context"]
        context[node_id] = {"approved": approved, "approver": approver}
        reached = set(state["reached"])
        if approved:
            reached.update(target for _, target in self.flow.nodes[node_id].outputs)
        return self._run(state["index"] + 1, state["order"], context, reached, req)

    def _run(
        self,
        start: int,
        order: list[str],
        context: dict,
        reached: set[str],
        approval_req=None,
    ) -> dict:
        """执行主循环；reached 之外的节点标记为 SKIPPED。"""
        for index in range(start, len(order)):
            node_id = order[index]
            node = self.flow.nodes[node_id]

            if node_id not in reached:
                self.log.add(
                    NodeRecord(node_id, node.name, node.kind, NodeStatus.SKIPPED,
                               error="上游分支未命中或前置节点失败")
                )
                continue

            started = time.perf_counter()
            params = resolve_params(node.params, context)
            try:
                if node.kind == "condition":
                    matched = bool(self.evaluator.evaluate(params.get("expression", ""), context))
                    output = {"matched": matched, "branch": "true" if matched else "false"}
                elif node.kind == "approval":
                    self.approval.request(node_id, params)
                    self.log.add(
                        NodeRecord(node_id, node.name, node.kind,
                                   NodeStatus.WAITING_APPROVAL, input=params)
                    )
                    self._state = {
                        "index": index, "order": order, "context": context,
                        "reached": set(reached), "node_id": node_id,
                    }
                    self._skip_remaining(order, index, reached)
                    return {"status": "waiting_approval", "node_id": node_id,
                            "context": context, "log": self.log}
                else:
                    piece = self.registry.get(node.piece)
                    output = piece.execute(params, context)
                    output = {**params, **output} if params else output
            except Exception as exc:
                self.log.add(
                    NodeRecord(
                        node_id, node.name, node.kind, NodeStatus.FAILED,
                        input=params, error=f"{type(exc).__name__}: {exc}",
                        duration_ms=(time.perf_counter() - started) * 1000,
                    )
                )
                self._state = None
                self._skip_remaining(order, index, reached)
                return {"status": "failed", "node_id": node_id, "error": str(exc),
                        "context": context, "log": self.log}

            self.log.add(
                NodeRecord(node_id, node.name, node.kind, NodeStatus.SUCCESS,
                           input=params, output=output,
                           duration_ms=(time.perf_counter() - started) * 1000)
            )
            context[node_id] = output
            context.update(output)  # 展开输出，后续条件可直接引用 score/category 等字段

            if node.kind == "condition":
                chosen = output["branch"]
                reached.update(
                    target for label, target in node.outputs if label == chosen
                )
            else:
                reached.update(target for _, target in node.outputs)

        self._state = None
        return {"status": "success", "context": context, "log": self.log,
                "approval": approval_req}

    def _skip_remaining(self, order: list[str], index: int, reached: set[str]) -> None:
        """挂起/失败时给尚未执行的节点补齐 SKIPPED 记录，保证日志完整。"""
        for nid in order[index + 1:]:
            if nid not in reached and self.log.get_or_none(nid) is None:
                node = self.flow.nodes[nid]
                self.log.add(
                    NodeRecord(nid, node.name, node.kind, NodeStatus.SKIPPED,
                               error="上游审批挂起或节点失败，未执行")
                )
