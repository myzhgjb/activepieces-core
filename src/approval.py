"""人工审批节点：流程执行到此处挂起，等待人工确认后恢复。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum


class ApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


@dataclass
class ApprovalRequest:
    """一次审批请求。"""

    node_id: str
    payload: dict
    status: ApprovalStatus = ApprovalStatus.PENDING
    approver: str = ""
    note: str = ""
    created_at: float = 0.0
    resolved_at: float = 0.0


class ApprovalNode:
    """审批请求管理器，供引擎挂起/恢复使用。

    真实系统里这里会落库并推送给审批人；mini 版用内存字典模拟同样的状态机。
    """

    def __init__(self) -> None:
        self.requests: dict[str, ApprovalRequest] = {}

    def request(self, node_id: str, payload: dict) -> ApprovalRequest:
        req = ApprovalRequest(node_id=node_id, payload=dict(payload), created_at=time.time())
        self.requests[node_id] = req
        return req

    def pending(self) -> list[ApprovalRequest]:
        return [r for r in self.requests.values() if r.status == ApprovalStatus.PENDING]

    def approve(self, node_id: str, approver: str, note: str = "") -> ApprovalRequest:
        req = self._resolve(node_id, approver, note)
        req.status = ApprovalStatus.APPROVED
        return req

    def reject(self, node_id: str, approver: str, note: str = "") -> ApprovalRequest:
        req = self._resolve(node_id, approver, note)
        req.status = ApprovalStatus.REJECTED
        return req

    def status(self, node_id: str) -> ApprovalStatus:
        if node_id not in self.requests:
            raise KeyError(f"审批请求不存在: {node_id}")
        return self.requests[node_id].status

    def _resolve(self, node_id: str, approver: str, note: str) -> ApprovalRequest:
        self.status(node_id)  # 不存在时抛 KeyError
        req = self.requests[node_id]
        if req.status != ApprovalStatus.PENDING:
            raise RuntimeError(f"审批请求已处理: {node_id} -> {req.status.value}")
        req.approver = approver
        req.note = note
        req.resolved_at = time.time()
        return req

    def reset(self) -> None:
        self.requests.clear()
