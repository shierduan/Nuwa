"""资产模型与授权记录。

三类资产（所有者不同，默认权限不同）：

- **user（用户资产）**：代码库、文件、账号、社交、日程、资金。默认**不可见、不可用**；
  只有用户显式授权 read / execute 后才可读取和调用，且外部副作用仍需人工确认。
- **agent（它的资产）**：记忆图谱、状态数据、技能库、工作区、模型、自身凭据。
  默认**可自主读写、可调用、可销毁、可消耗**（在资产声明的 operations 范围内）。
- **delegated（授权资产）**：用户显式授予的部分用户资产。按授权范围使用，带期限、可撤销。

核心规则：**授权是资产从"用户"流向"它"的唯一通道**；未授权的用户资产等同不可见。

风险分级决定是否需要人工确认：

- L0 自主资产（自身，可读写/调用/销毁/消耗）→ 自动执行 + 审计
- L1 只读授权资产 → 自动执行 + 通知
- L2 可逆写入 → 按策略 + 可撤销
- L3 不可逆 / 外部副作用 → **必须人工确认**（授权读/调用不等于免除确认）

存储：JSON 落盘（与 skill_states.json 同一轻量范式），不引入新依赖。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- 枚举常量

class AssetKind:
    """资产归属类别"""
    USER = "user"            # 用户资产：默认不可见不可用
    AGENT = "agent"          # 它的资产：默认可自主使用
    DELEGATED = "delegated"  # 授权资产：按授权范围使用


class RiskLevel:
    """风险分级"""
    L0 = 0   # 自主资产：可读写、可调用、可销毁、可消耗（限自身）
    L1 = 1   # 只读授权资产
    L2 = 2   # 可逆写入
    L3 = 3   # 不可逆 / 外部副作用

    NAMES = {0: "L0 自主资产", 1: "L1 只读授权", 2: "L2 可逆写入", 3: "L3 外部副作用"}

    @classmethod
    def requires_confirmation(cls, level: int) -> bool:
        """L3 必须人工确认"""
        return int(level) >= cls.L3

    @classmethod
    def name(cls, level: int) -> str:
        return cls.NAMES.get(int(level), f"L{level} 未知")


# L0 自主资产的完整操作集：可读写、可调用、可销毁、可消耗（限自身资产）
# agent 资产是否在声明中使用这些操作由各类资产自行决定（如技能仅声明 execute）。
AGENT_OPERATIONS = ["read", "write", "execute", "destroy", "consume"]

# 非副作用操作：授权后即使资产整体为 L3，也可读取/调用而不必逐次确认。
# 副作用操作（send / destroy / pay 等）不在此列，始终按风险等级要求确认。
NON_SIDE_EFFECT_OPERATIONS = ["read", "execute"]


# ---------------------------------------------------------------- 数据结构

@dataclass
class Asset:
    """一项资产"""

    id: str
    name: str
    kind: str = AssetKind.USER
    risk: int = RiskLevel.L1
    description: str = ""
    # 允许的操作类型（如 read / write / execute / send）
    operations: List[str] = field(default_factory=lambda: ["read"])
    # 资源定位（如路径、账号标识），仅作记录
    resource: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Grant:
    """一条授权记录：用户把某项资产的某些操作授予它"""

    asset_id: str
    operations: List[str] = field(default_factory=lambda: ["read"])
    # 授权范围约束（如路径前缀、域名白名单）；空表示不限
    scope: List[str] = field(default_factory=list)
    # 到期时间戳；None 表示长期有效
    expires_at: Optional[float] = None
    granted_at: float = field(default_factory=time.time)
    note: str = ""
    revoked: bool = False

    def is_active(self, now: Optional[float] = None) -> bool:
        """是否处于有效期内且未被撤销"""
        if self.revoked:
            return False
        if self.expires_at is None:
            return True
        return (now if now is not None else time.time()) < self.expires_at

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Grant":
        return cls(
            asset_id=str(data.get("asset_id", "")),
            operations=list(data.get("operations") or ["read"]),
            scope=list(data.get("scope") or []),
            expires_at=data.get("expires_at"),
            granted_at=float(data.get("granted_at") or time.time()),
            note=str(data.get("note", "")),
            revoked=bool(data.get("revoked", False)),
        )


# ---------------------------------------------------------------- 注册表

class AssetRegistry:
    """资产与授权的注册表（JSON 持久化）"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._assets: Dict[str, Asset] = {}
        self._grants: Dict[str, Grant] = {}
        self._load()
        self._register_builtin_assets()

    # ---------------- 持久化 ----------------

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("读取资产注册表失败: %s", e)
            return
        for item in data.get("assets") or []:
            try:
                asset = Asset(**item)
                self._assets[asset.id] = asset
            except TypeError as e:
                logger.warning("跳过非法资产记录 %r: %s", item, e)
        for item in data.get("grants") or []:
            try:
                grant = Grant.from_dict(item)
                self._grants[grant.asset_id] = grant
            except (TypeError, ValueError) as e:
                logger.warning("跳过非法授权记录 %r: %s", item, e)

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "assets": [a.to_dict() for a in self._assets.values()],
                "grants": [g.to_dict() for g in self._grants.values()],
            }
            self.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as e:
            logger.warning("保存资产注册表失败: %s", e)

    # ---------------- 内置资产 ----------------

    def _register_builtin_assets(self) -> None:
        """登记内置资产

        - agent 资产：默认可自主读写、调用、销毁、消耗（L0，限自身）
        - user 资产占位：主动消息渠道默认**不可见不可用**，只有用户显式
          授权 read/execute 后才可读取和调用；L3 外部副作用仍须人工确认。
          它让"社交饥渴 → 想说话"这条意图有明确的资产边界。
        """
        builtins = [
            Asset(
                id="agent.memory",
                name="记忆图谱与记忆皮层",
                kind=AssetKind.AGENT,
                risk=RiskLevel.L0,
                description="它自己的长期记忆：向量库、图谱、巩固结果",
                operations=list(AGENT_OPERATIONS),
            ),
            Asset(
                id="agent.state",
                name="自身状态与情绪",
                kind=AssetKind.AGENT,
                risk=RiskLevel.L0,
                description="17 维状态向量、情绪谱、神经递质",
                operations=list(AGENT_OPERATIONS),
            ),
            Asset(
                id="agent.skills",
                name="技能库",
                kind=AssetKind.AGENT,
                risk=RiskLevel.L0,
                description="已注册技能及其正文",
                operations=list(AGENT_OPERATIONS),
            ),
            Asset(
                id="user.channel.message",
                name="主动消息渠道（用户资产）",
                kind=AssetKind.USER,
                risk=RiskLevel.L3,
                description="用户社交渠道：授权 read/execute 后可读取调用，send 仍需人工确认",
                operations=["read", "execute", "send"],
            ),
        ]
        for asset in builtins:
            self._assets.setdefault(asset.id, asset)

    # ---------------- 查询 ----------------

    def get_asset(self, asset_id: str) -> Optional[Asset]:
        return self._assets.get(asset_id)

    def list_assets(self) -> List[Dict[str, Any]]:
        """列出全部资产，附带授权状态"""
        result = []
        for asset in sorted(self._assets.values(), key=lambda a: a.id):
            grant = self._grants.get(asset.id)
            result.append({
                **asset.to_dict(),
                "risk_name": RiskLevel.name(asset.risk),
                "authorized": self.is_authorized(asset.id),
                "grant": grant.to_dict() if grant else None,
            })
        return result

    def is_authorized(self, asset_id: str, operation: str = "read",
                      resource: str = "") -> bool:
        """判断某项操作是否已被授权

        - agent 资产：默认可用，但**操作类型仍须在资产声明的 operations 内**
          （否则 agent 资产的 delete/send 等未声明操作会被无条件放行）
        - user / delegated 资产：必须有有效授权，且操作与范围匹配
        """
        asset = self._assets.get(asset_id)
        if asset is None:
            return False

        if asset.kind == AssetKind.AGENT:
            return operation in asset.operations

        grant = self._grants.get(asset_id)
        if grant is None or not grant.is_active():
            return False
        if operation not in grant.operations:
            return False
        # 范围约束：非空时要求 resource 落在某个前缀下
        if grant.scope and resource:
            if not any(resource.startswith(prefix) for prefix in grant.scope):
                return False
        return True

    # ---------------- 变更 ----------------

    def register_asset(self, asset: Asset) -> None:
        with self._lock:
            self._assets[asset.id] = asset
            self._save()

    def grant(self, asset_id: str, operations: Optional[List[str]] = None,
              scope: Optional[List[str]] = None,
              expires_at: Optional[float] = None,
              note: str = "") -> Grant:
        """授予某项资产的操作权（仅 user / delegated 资产需要）"""
        asset = self._assets.get(asset_id)
        if asset is None:
            raise KeyError(f"资产不存在: {asset_id}")
        if asset.kind == AssetKind.AGENT:
            raise ValueError("agent 资产默认可用，无需授权")

        grant = Grant(
            asset_id=asset_id,
            operations=list(operations or ["read"]),
            scope=list(scope or []),
            expires_at=expires_at,
            note=note,
        )
        with self._lock:
            self._grants[asset_id] = grant
            # 授权后资产归属转为 delegated
            asset.kind = AssetKind.DELEGATED
            self._save()
        logger.info("已授权资产 %s: operations=%s scope=%s expires=%s",
                    asset_id, grant.operations, grant.scope, grant.expires_at)
        return grant

    def revoke(self, asset_id: str) -> bool:
        """撤销授权（资产回归 user，默认不可见）"""
        asset = self._assets.get(asset_id)
        if asset is None or asset_id not in self._grants:
            return False
        with self._lock:
            self._grants.pop(asset_id, None)
            if asset.kind == AssetKind.DELEGATED:
                asset.kind = AssetKind.USER
            self._save()
        logger.info("已撤销资产授权: %s", asset_id)
        return True


def get_asset_registry(data_dir: str = "data", project_name: str = "nuwa") -> AssetRegistry:
    """按项目数据目录构造资产注册表"""
    return AssetRegistry(Path(data_dir) / project_name / "assets.json")
