"""集成组件层：对应 ActivePieces 的 Piece 概念。

每个 Piece 是一个可复用的动作单元，统一暴露 execute(params, context) 接口。
引擎只依赖这个接口，不关心组件内部是发邮件、写 CRM 还是调用 AI。
本模块全部使用内存数据结构模拟外部系统，保证离线可运行、结果可断言。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from .conditions import get_path


class BasePiece(ABC):
    """所有集成组件的基类。"""

    name = "base"

    @abstractmethod
    def execute(self, params: dict, context: dict) -> dict:
        """执行组件动作，返回可被后续节点引用的字典。"""

    @staticmethod
    def _maybe_fail(params: dict) -> None:
        """演示用：params 中带 fail=True 时模拟外部服务抛错。"""
        if params.get("fail"):
            raise RuntimeError(f"{params.get('fail')}：外部服务调用失败")


class WebhookPiece(BasePiece):
    """Webhook 触发器：接收外部事件负载，作为流程输入。"""

    name = "webhook"

    def execute(self, params: dict, context: dict) -> dict:
        self._maybe_fail(params)
        lead = dict(params.get("payload") or {})
        return {"received": True, "event": params.get("event", "new_lead"), "lead": lead}


class AIClassifyPiece(BasePiece):
    """AI 分类组件：按关键词与描述长度给线索打分（模拟模型推理）。"""

    name = "ai_classify"

    HIGH_VALUE_WORDS = ("预算", "采购", "企业版", "签约", "VIP")
    LOW_VALUE_WORDS = ("试用", "咨询", "免费")

    def execute(self, params: dict, context: dict) -> dict:
        self._maybe_fail(params)
        text = str(params.get("text", ""))
        score = 50
        category = "普通线索"
        for word in self.HIGH_VALUE_WORDS:
            if word in text:
                score += 20
        for word in self.LOW_VALUE_WORDS:
            if word in text:
                score -= 15
        score = max(0, min(100, score))
        if score >= 80:
            category = "高价值"
        elif score <= 35:
            category = "低价值"
        return {"category": category, "score": score, "text": text}


class CRMPiece(BasePiece):
    """CRM 组件：按邮箱去重写入线索，并更新阶段。"""

    name = "crm"

    def __init__(self) -> None:
        self.leads: dict[str, dict] = {}

    def execute(self, params: dict, context: dict) -> dict:
        self._maybe_fail(params)
        email = str(params.get("email", "unknown@example.com"))
        record = {
            "email": email,
            "name": params.get("name", ""),
            "stage": params.get("stage", "new"),
        }
        is_new = email not in self.leads
        self.leads[email] = record
        return {"lead_id": f"lead-{len(self.leads):03d}", "created": is_new, **record}


class GmailPiece(BasePiece):
    """邮件组件：把通知写入发件箱（不联网）。"""

    name = "gmail"

    def __init__(self) -> None:
        self.outbox: list[dict] = []

    def execute(self, params: dict, context: dict) -> dict:
        self._maybe_fail(params)
        message = {
            "to": params.get("to", "sales@example.com"),
            "subject": params.get("subject", "流程通知"),
            "body": params.get("body", ""),
        }
        self.outbox.append(message)
        return {"sent": True, **message}


class SheetPiece(BasePiece):
    """表格组件：追加一行记录，模拟归档。"""

    name = "sheet"

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def execute(self, params: dict, context: dict) -> dict:
        self._maybe_fail(params)
        row = dict(params.get("row") or {})
        row["_row"] = len(self.rows) + 1
        self.rows.append(row)
        return {"appended": True, "row": row, "total_rows": len(self.rows)}


class PieceRegistry:
    """组件注册表：按名称查找 Piece，支持运行时扩展。"""

    def __init__(self, builtin: bool = True) -> None:
        self._pieces: dict[str, BasePiece] = {}
        if builtin:
            for piece in (
                WebhookPiece(),
                AIClassifyPiece(),
                CRMPiece(),
                GmailPiece(),
                SheetPiece(),
            ):
                self.register(piece)

    def register(self, piece: BasePiece) -> None:
        self._pieces[piece.name] = piece

    def get(self, name: str) -> BasePiece:
        if name not in self._pieces:
            raise KeyError(f"未注册的组件: {name}（可用: {', '.join(self.names())}）")
        return self._pieces[name]

    def names(self) -> list[str]:
        return sorted(self._pieces)


def resolve_value(value: object, context: dict) -> object:
    """把字符串参数解析成上下文引用（如 {{lead.email}}）或字面量。"""
    if isinstance(value, str) and value.startswith("{{") and value.endswith("}}"):
        return get_path(context, value[2:-2].strip())
    return value


def resolve_params(params: dict, context: dict) -> dict:
    """解析一整套节点参数中的模板引用。"""
    return {key: resolve_value(value, context) for key, value in params.items()}
