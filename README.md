# ActivePieces mini — 可视化 AI 工作流自动化（核心功能精简实现）

> 用 Python 标准库复刻 ActivePieces 的核心能力：**DAG 工作流引擎 / 集成组件 / 条件分支 / 人工审批 / 逐节点执行日志**。零第三方依赖，开箱即跑。

本项目是「AI 企业提效开源项目拆解」系列作品之一。原版是带拖拽画布的低代码自动化平台，这里把最值得学习的架构内核抽出来，做成一个能读懂、能运行、能改的完整实现。

## 一、它解决什么问题

企业自动化场景里，经常需要把「新线索进入 → AI 分类 → 写 CRM → 主管确认 → 发通知」串成一条流程。手工串联会面临：

| 痛点 | 本项目的解法 |
| --- | --- |
| 步骤之间有依赖，执行顺序难维护 | `FlowEngine` 用 Kahn 算法做 DAG 拓扑排序，环依赖直接报错 |
| 每接一个外部系统都要重写调用 | `PieceRegistry` 统一 `execute()` 接口，gmail / crm / sheet / webhook 即插即用 |
| 不同线索要走不同路径 | `ConditionEvaluator` 求值表达式，按 true/false 分支裁剪后续节点 |
| 关键动作需要人工把关 | `ApprovalNode` 挂起流程，审批通过后从断点恢复 |
| 出错后说不清卡在哪 | `ExecutionLog` 逐节点记录输入输出、状态、异常类型与耗时 |

## 二、核心架构

```
                 ┌──────────────────────────────────┐
   Flow（节点+边） │  FlowEngine：拓扑排序 / 分支裁剪   │
   ─────────────► │  挂起恢复 / 失败阻断 / 日志落盘    │
                 └───────┬──────────┬──────────┬─────┘
                         ▼          ▼          ▼
                 PieceRegistry  ConditionEvaluator  ApprovalNode
                 webhook/AI/     and/or/比较/     PENDING →
                 crm/mail/sheet  字段路径          APPROVED/REJECTED
                         │
                   ExecutionLog（SUCCESS/FAILED/SKIPPED/WAITING_APPROVAL）
```

关键设计：

- **Flow 与 FlowEngine 解耦**：Flow 只保存节点和带标签的边（`next` / `true` / `false`），引擎负责调度。条件节点要求同时具备 true/false 两条出边，否则 `validate()` 拒绝执行。
- **分支裁剪**：执行时维护 `reached` 可达集，条件节点只把命中分支的后继加入；未命中的节点写 `SKIPPED` 日志，不会误执行。
- **审批断点续跑**：遇到审批节点时把「拓扑顺序 + 上下文 + 可达集 + 游标」保存进 `_state` 并返回 `waiting_approval`；`resume()` 从断点继续，拒绝则后续节点全部跳过。
- **失败细化**：异常记录为 `RuntimeError: CRM 接口超时...`，同时保留原始输入、节点耗时；下游统一 `SKIPPED`，便于复盘。

## 三、目录结构

```
activepieces/
├── src/
│   ├── __init__.py
│   ├── conditions.py   # 表达式求值：比较 / and / or / not / contains / 字段路径
│   ├── pieces.py       # Piece 抽象 + 5 个内置组件 + 注册表 + 模板参数解析
│   ├── approval.py     # 审批请求状态机
│   ├── engine.py       # 核心：Flow / FlowEngine / ExecutionLog / NodeRecord
│   └── cli.py          # 命令行演示入口
├── tests/
│   ├── test_engine.py        # 18 项单元测试
│   └── make_screenshots.py   # 截图生成脚本
├── screenshots/
│   ├── 01-cli-demo.png
│   ├── 02-failure-demo.png
│   └── 03-unit-tests.png
└── README.md
```

## 四、运行过程（本人实测，Windows + Python 3.13）

### 环境要求

仅 Python 3.8+，无需 pip 安装任何包。生成截图时才需要 Pillow（可选）。

### 步骤 1：运行核心能力演示

```bash
cd activepieces
python -m src.cli demo
```

实际输出见截图 `screenshots/01-cli-demo.png`：

![CLI 演示](screenshots/01-cli-demo.png)

演示依次验证四件事：

1. **拓扑排序**：`webhook → ai → check → crm → archive → approval → mail`
2. **挂起**：执行到「主管确认」返回 `waiting_approval`，此时「发通知」为 `SKIPPED`
3. **恢复**：调用 `resume(True, approver="销售主管")` 后「发通知」变为 `SUCCESS`，低价值归档分支保持 `SKIPPED`
4. **落库结果**：CRM 写入 1 条线索、发件箱 1 封邮件、归档表 0 行；日志统计 `SUCCESS 6 / SKIPPED 1`

### 步骤 2：运行单元测试

```bash
python -m unittest discover -s tests -v
```

实际输出见截图 `screenshots/03-unit-tests.png`：

![单元测试](screenshots/03-unit-tests.png)

18 项测试覆盖拓扑排序、环检测、重复节点、组件执行、模板解析、未知组件、条件比较/组合/字段路径、线性执行、分支跳过、审批挂起与恢复、审批拒绝、失败日志、日志统计，全部通过（`Ran 18 tests ... OK`）。

### 步骤 3：查看失败处理与图结构（可选）

```bash
python -m src.cli fail
python -m src.cli graph
```

`fail` 让 CRM 节点模拟接口超时，输出见截图 `screenshots/02-failure-demo.png`：

![失败处理](screenshots/02-failure-demo.png)

实测输出：

```text
失败演示结果: failed | CRM 接口超时：外部服务调用失败
更新CRM   action  FAILED   0.016  RuntimeError: CRM 接口超时：外部服务调用失败
发通知    action  SKIPPED  0.000  上游审批挂起或节点失败，未执行
日志统计: {'total': 3, 'counts': {'SUCCESS': 1, 'FAILED': 1, 'SKIPPED': 1}, ...}
```

### 步骤 4：重新生成截图（可选）

```bash
pip install pillow
"C:/Users/mayuzhou/.workbuddy/binaries/python/envs/default/Scripts/python.exe" tests/make_screenshots.py
```

## 五、扩展自己的 Piece

```python
from src.pieces import BasePiece, PieceRegistry
from src.engine import Flow, FlowEngine, Node

class SlackPiece(BasePiece):
    name = "slack"

    def execute(self, params: dict, context: dict) -> dict:
        return {"sent": True, "channel": params.get("channel", "#general")}

registry = PieceRegistry()
registry.register(SlackPiece())
flow = Flow("demo")
flow.add_node(Node("s", "发 Slack", "action", "slack", {"channel": "#sales"}))
print(FlowEngine(flow, registry).execute()["status"])
```

> 真实系统中把 `execute()` 换成 HTTP 调用即可，引擎代码无需改动；密钥请从环境变量读取，不要提交到仓库。

## 六、和原版 ActivePieces 的差距

这是教学向精简实现，刻意省略了：拖拽式前端画布、几百个官方集成组件、云数据库与租户隔离、分布式 worker、定时触发与 Webhook 服务、可视化运行历史界面。保留的是最核心的设计思想——**图定义与执行引擎分离 + 组件可插拔 + 分支裁剪 + 审批断点 + 全量日志**。代码约 600 行，适合作为理解工作流自动化项目的入口。

## 七、许可

MIT — 可自由使用、修改、商用。
