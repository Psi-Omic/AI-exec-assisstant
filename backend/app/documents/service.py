"""Document metadata (title, link, tags, project). Full document RAG is deferred (spec section 27)."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, User
from ..tasks.service import TaskService, tokens


class DocumentService:
    def __init__(self, db: Session, user: User, actor: str = "user"):
        self.db, self.user, self.actor = db, user, actor
        self.tasks = TaskService(db, user, actor)

    def register(self, title: str, path_or_url: str, source: str | None = None, project: str | None = None,
                 tags: list[str] | None = None, reason: str | None = None) -> tuple[Document, bool]:
        existing = self.db.scalar(select(Document).where(Document.user_id == self.user.id, Document.path_or_url == path_or_url))
        if existing:
            return existing, False
        p = self.tasks.project(project) if project else None
        d = Document(user_id=self.user.id, title=title[:300], path_or_url=path_or_url, source=source,
                     project_id=p.id if p else None, tags=[t.strip() for t in (tags or []) if t.strip()][:20])
        self.db.add(d)
        self.db.flush()
        self.tasks.audit("create", "Document", d.id, None, {"title": d.title}, reason)
        return d, True

    def search(self, query: str | None = None, project_id: uuid.UUID | None = None, tags: list[str] | None = None,
               limit: int = 10) -> list[Document]:
        q = select(Document).where(Document.user_id == self.user.id)
        if project_id:
            q = q.where(Document.project_id == project_id)
        qt = tokens(query)
        scored = []
        for d in self.db.scalars(q):
            dtags = {t.lower() for t in d.tags or []}
            if tags and not {t.lower() for t in tags} & dtags:
                continue
            score = len(qt & (tokens(d.title) | dtags)) if query else 1
            if query and not score:
                continue
            scored.append((score, d))
        scored.sort(key=lambda x: -x[0])
        return [d for _, d in scored[:limit]]

    def as_dict(self, d: Document) -> dict:
        return {"id": str(d.id), "title": d.title, "path_or_url": d.path_or_url, "source": d.source,
                "project_id": str(d.project_id) if d.project_id else None, "tags": d.tags}
