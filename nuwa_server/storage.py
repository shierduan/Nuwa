"""
现代化会话存储层 (SQLModel + aiosqlite 异步 ORM)
================================================

- 类型安全：SQLModel（Pydantic v2 + SQLAlchemy 2.0）模型即 API Schema
- 异步原生：aiosqlite 驱动，与 FastAPI 事件循环零阻塞
- 自动迁移：首次启动时若检测到旧版 sessions.db 手写表数据，自动导入新库

表:
- session:  会话元数据（标题/来源/模型/时间/token 统计）
- message:  消息记录（角色/内容/思考/技能/token）
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import selectinload
from sqlmodel import Field, SQLModel, select
from sqlalchemy import func, text

logger = logging.getLogger(__name__)


# ======================================================================
# ORM 模型（同时充当 API Schema）
# ======================================================================

class SessionRecord(SQLModel, table=True):
    """会话元数据"""
    __tablename__ = "session"

    id: str = Field(primary_key=True)
    title: str = Field(default="新会话", index=True)
    source: str = Field(default="web")
    model: str = Field(default="")
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time, index=True)
    message_count: int = Field(default=0)
    total_tokens: int = Field(default=0)


class MessageRecord(SQLModel, table=True):
    """消息记录"""
    __tablename__ = "message"

    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(foreign_key="session.id", index=True)
    role: str
    content: str = Field(default="")
    thought: str = Field(default="")
    skill: str = Field(default="")
    tokens: int = Field(default=0)
    created_at: float = Field(default_factory=time.time)


def estimate_tokens(text: str) -> int:
    """粗略 token 估算：中文≈1 token/字，英文≈1 token/4字符"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if '\u4e00' <= ch <= '\u9fff')
    other = len(text) - cjk
    return max(1, cjk + other // 4)


# ======================================================================
# 异步存储门面（对外接口与旧 SessionStore 保持语义一致，方法均为 async）
# ======================================================================

class AsyncSessionStore:
    """异步会话存储（SQLModel）"""

    def __init__(self, db_path: str = "data/nuwa/web/nuwa.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.engine: AsyncEngine = create_async_engine(
            f"sqlite+aiosqlite:///{self.db_path.as_posix()}",
            echo=False,
            connect_args={"check_same_thread": False},
        )
        self._legacy_done = False

    async def init(self) -> None:
        """建表 + 旧库迁移（幂等）"""
        async with self.engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        if not self._legacy_done:
            await self._migrate_legacy()
            self._legacy_done = True

    async def close(self) -> None:
        await self.engine.dispose()

    # ------------------------------------------------------------------
    # 旧库迁移
    # ------------------------------------------------------------------

    async def _migrate_legacy(self) -> None:
        legacy = self.db_path.parent / "sessions.db"
        if not legacy.exists():
            return
        try:
            src = sqlite3.connect(str(legacy))
            src.row_factory = sqlite3.Row
            sessions = src.execute("SELECT * FROM sessions").fetchall()
            messages = src.execute("SELECT * FROM messages").fetchall()
            src.close()
            if not sessions:
                return
            async with AsyncSession(self.engine, expire_on_commit=False) as session:
                for r in sessions:
                    session.add(SessionRecord(
                        id=r["id"], title=r["title"], source=r["source"],
                        model=r["model"], created_at=r["created_at"],
                        updated_at=r["updated_at"],
                        message_count=r["message_count"], total_tokens=r["total_tokens"],
                    ))
                for r in messages:
                    session.add(MessageRecord(
                        session_id=r["session_id"], role=r["role"], content=r["content"],
                        thought=r["thought"], skill=r["skill"], tokens=r["tokens"],
                        created_at=r["created_at"],
                    ))
                await session.commit()
            legacy.rename(legacy.with_suffix(".db.migrated"))
            logger.info("旧会话库迁移完成: %d 会话 / %d 消息", len(sessions), len(messages))
        except Exception as e:
            logger.warning("旧会话库迁移跳过: %s", e)

    # ------------------------------------------------------------------
    # 会话
    # ------------------------------------------------------------------

    async def create_session(self, title: str = "新会话", source: str = "web",
                             model: str = "") -> Dict[str, Any]:
        now = time.time()
        sid = uuid.uuid4().hex[:16]
        rec = SessionRecord(id=sid, title=title, source=source, model=model,
                            created_at=now, updated_at=now)
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            s.add(rec)
            await s.commit()
        return rec.model_dump()

    async def get_session(self, sid: str) -> Optional[Dict[str, Any]]:
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            rec = await s.get(SessionRecord, sid)
            return rec.model_dump() if rec else None

    async def list_sessions(self, limit: int = 100, search: str = "") -> List[Dict[str, Any]]:
        stmt = select(SessionRecord)
        if search:
            like = f"%{search}%"
            ids = select(MessageRecord.session_id).where(MessageRecord.content.like(like))
            stmt = stmt.where(
                SessionRecord.title.like(like) | SessionRecord.id.in_(ids)
            )
        stmt = stmt.order_by(SessionRecord.updated_at.desc()).limit(limit)
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            rows = (await s.execute(stmt)).scalars().all()
            return [r.model_dump() for r in rows]

    async def rename_session(self, sid: str, title: str) -> bool:
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            rec = await s.get(SessionRecord, sid)
            if rec is None:
                return False
            rec.title, rec.updated_at = title, time.time()
            s.add(rec)
            await s.commit()
            return True

    async def delete_session(self, sid: str) -> bool:
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            rec = await s.get(SessionRecord, sid)
            if rec is None:
                return False
            await s.delete(rec)
            msgs = (await s.execute(
                select(MessageRecord).where(MessageRecord.session_id == sid)
            )).scalars().all()
            for m in msgs:
                await s.delete(m)
            await s.commit()
            return True

    # ------------------------------------------------------------------
    # 消息
    # ------------------------------------------------------------------

    async def add_message(self, sid: str, role: str, content: str,
                          thought: str = "", skill: str = "", tokens: int = 0) -> Dict[str, Any]:
        now = time.time()
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            s.add(MessageRecord(session_id=sid, role=role, content=content,
                                thought=thought, skill=skill, tokens=tokens, created_at=now))
            rec = await s.get(SessionRecord, sid)
            if rec:
                rec.updated_at = now
                rec.message_count += 1
                rec.total_tokens += tokens
                s.add(rec)
            await s.commit()
        return {"session_id": sid, "role": role, "content": content,
                "thought": thought, "skill": skill, "tokens": tokens, "created_at": now}

    async def get_messages(self, sid: str, limit: int = 500) -> List[Dict[str, Any]]:
        stmt = (select(MessageRecord)
                .where(MessageRecord.session_id == sid)
                .order_by(MessageRecord.id.asc()).limit(limit))
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            rows = (await s.execute(stmt)).scalars().all()
            return [r.model_dump() for r in rows]

    async def search_messages(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        """全文搜索（LIKE；中文连续文本友好，量级足够）"""
        like = f"%{query}%"
        stmt = (select(MessageRecord, SessionRecord.title)
                .join(SessionRecord, MessageRecord.session_id == SessionRecord.id)
                .where(MessageRecord.content.like(like))
                .order_by(MessageRecord.created_at.desc()).limit(limit))
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            rows = (await s.execute(stmt)).all()
            return [{**m.model_dump(), "session_title": t} for m, t in rows]

    # ------------------------------------------------------------------
    # 用量分析
    # ------------------------------------------------------------------

    async def analytics(self, days: int = 30) -> Dict[str, Any]:
        since = time.time() - days * 86400
        async with AsyncSession(self.engine, expire_on_commit=False) as s:
            total = (await s.execute(
                select(func.coalesce(func.sum(MessageRecord.tokens), 0),
                       func.count(MessageRecord.id))
                .where(MessageRecord.created_at >= since)
            )).one()
            daily = (await s.execute(text(
                "SELECT date(created_at, 'unixepoch', 'localtime') AS day, "
                "COALESCE(SUM(tokens), 0) AS tokens, COUNT(*) AS messages "
                f"FROM message WHERE created_at >= {float(since)} "
                "GROUP BY day ORDER BY day ASC"
            ))).all()
            sessions_n = (await s.execute(
                select(func.count(SessionRecord.id)).where(SessionRecord.created_at >= since)
            )).scalar_one()
        return {
            "days": days,
            "total_tokens": int(total[0]),
            "total_messages": int(total[1]),
            "sessions": int(sessions_n),
            "daily": [{"day": d[0], "tokens": int(d[1]), "messages": int(d[2])} for d in daily],
        }
