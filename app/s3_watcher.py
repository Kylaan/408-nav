import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config

from .analyzer import analyze_html
from .config import settings
from .db import Database

logger = logging.getLogger(__name__)


class S3Watcher:
    def __init__(self, db: Database):
        self.db = db
        self.local_root = Path(settings.data_dir) / "animations"
        self.local_root.mkdir(parents=True, exist_ok=True)
        self.client = self._build_client()

    def _build_client(self):
        kwargs = dict(
            region_name=settings.s3_region or "us-east-1",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )
        if settings.s3_access_key:
            kwargs["aws_access_key_id"] = settings.s3_access_key
        if settings.s3_secret_key:
            kwargs["aws_secret_access_key"] = settings.s3_secret_key
        if settings.s3_endpoint_url:
            kwargs["endpoint_url"] = settings.s3_endpoint_url
        return boto3.client("s3", **kwargs)

    # ---------- public ----------

    def scan(self) -> dict:
        if not settings.s3_bucket:
            logger.warning("S3_BUCKET 未配置，跳过扫描")
            return {"added": 0, "updated": 0, "removed": 0, "skipped": True}

        objects = list(self._list_html_objects())
        seen: set[str] = {o["Key"] for o in objects}

        # ---- pass 1：解析每个对象的内容指纹，仅在内容变化时才下载 ----
        records: dict[str, dict] = {}
        for obj in objects:
            key = obj["Key"]
            size = int(obj["Size"])
            last_mod = obj["LastModified"].astimezone(timezone.utc).isoformat()
            existing = self.db.get(key)

            # 该 S3 端点不返回可用 ETag，用 (size, last_modified) 判定未变
            unchanged = (
                existing is not None
                and existing["size"] == size
                and existing["last_modified"] == last_mod
                and existing["content_hash"]
            )
            if unchanged:
                records[key] = {
                    "key": key, "size": size, "last_modified": last_mod,
                    "content_hash": existing["content_hash"],
                    "local_path": existing["local_path"],
                    "folder": existing["folder"],
                    "existing": existing, "changed": False,
                }
                continue

            try:
                local_path = self._download(key)
            except Exception:
                logger.exception("下载失败：%s", key)
                continue

            rel_local = str(local_path.relative_to(Path(settings.data_dir))).replace("\\", "/")
            records[key] = {
                "key": key, "size": size, "last_modified": last_mod,
                "content_hash": self._md5(local_path),
                "local_path": rel_local,
                "folder": self._folder_from_key(key),
                "existing": existing, "changed": True,
            }

        # ---- pass 2：按内容指纹分组，每组选一个 canonical，其余标记为重复 ----
        groups: dict[str, list[str]] = {}
        for key, rec in records.items():
            groups.setdefault(rec["content_hash"], []).append(key)
        canonical = {h: self._canonical_key(keys) for h, keys in groups.items()}

        # ---- pass 3：仅对 canonical 调用 DeepSeek，逐条写库 ----
        added = updated = 0
        for key, rec in records.items():
            existing = rec["existing"]
            is_dup = key != canonical[rec["content_hash"]]

            if is_dup:
                # 重复内容：不调用 DeepSeek，沿用旧分析（或回退文件名/文件夹）
                analysis = self._analysis_from_existing(existing, key, rec["folder"])
                analyzed_at = existing["analyzed_at"] if existing else None
            elif rec["changed"] or not (existing and existing["title"]):
                a = analyze_html(
                    key=key, folder=rec["folder"],
                    local_path=Path(settings.data_dir) / rec["local_path"],
                )
                analysis = {
                    "title": a["title"], "category": a["category"],
                    "summary": a["summary"],
                    "tags": json.dumps(a["tags"], ensure_ascii=False),
                }
                analyzed_at = datetime.now(timezone.utc).isoformat()
            else:
                # canonical 且内容未变：沿用旧分析
                analysis = self._analysis_from_existing(existing, key, rec["folder"])
                analyzed_at = existing["analyzed_at"]

            self.db.upsert(
                key=key,
                etag="",
                size=rec["size"],
                last_modified=rec["last_modified"],
                local_path=rec["local_path"],
                folder=rec["folder"],
                content_hash=rec["content_hash"],
                is_duplicate=1 if is_dup else 0,
                title=analysis["title"],
                category=analysis["category"],
                summary=analysis["summary"],
                tags=analysis["tags"],
                analyzed_at=analyzed_at,
            )

            tag = " [重复]" if is_dup else f" -> {analysis['category']}"
            if existing is None:
                added += 1
                logger.info("已新增：%s%s", key, tag)
            elif rec["changed"]:
                updated += 1
                logger.info("已更新：%s%s", key, tag)

        removed = 0
        for stale_key in self.db.all_keys() - seen:
            row = self.db.get(stale_key)
            if row:
                self._remove_local(row["local_path"])
            self.db.delete(stale_key)
            removed += 1
            logger.info("已删除：%s", stale_key)

        dup_count = sum(1 for r in records.values()
                        if r["key"] != canonical[r["content_hash"]])
        logger.info("扫描结束：+%d  ~%d  -%d  （隐藏重复 %d）", added, updated, removed, dup_count)
        return {
            "added": added, "updated": updated, "removed": removed,
            "duplicates": dup_count, "skipped": False,
        }

    # ---------- helpers ----------

    # 文件名里疑似"同步冲突 / 重名副本"的特征，这类副本在去重时排到最后
    _CONFLICT_RE = re.compile(r"(\s\d+|\(\d+\)|副本|conflict|冲突)", re.IGNORECASE)

    @staticmethod
    def _md5(path: Path) -> str:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    @classmethod
    def _canonical_key(cls, keys: list[str]) -> str:
        """同一内容的多个 key 里挑一个"最规范"的：
        非冲突副本优先 → 路径越深（带学科/类别文件夹）越优先 → key 越短 → 字典序。"""
        def score(k: str):
            name = k.rsplit("/", 1)[-1]
            stem = name[:-5] if name.lower().endswith(".html") else name
            is_conflict = 1 if cls._CONFLICT_RE.search(stem) else 0
            return (is_conflict, -k.count("/"), len(k), k)
        return min(keys, key=score)

    @staticmethod
    def _analysis_from_existing(existing, key: str, folder: str) -> dict:
        """复用旧分析结果；没有旧记录时回退到文件名/文件夹。"""
        if existing:
            return {
                "title": existing["title"] or Path(key).stem,
                "category": existing["category"] or folder or "其他",
                "summary": existing["summary"] or "",
                "tags": existing["tags"] or "[]",
            }
        return {
            "title": Path(key).stem,
            "category": folder or "其他",
            "summary": "",
            "tags": json.dumps([folder] if folder else [], ensure_ascii=False),
        }

    def _list_html_objects(self):
        paginator = self.client.get_paginator("list_objects_v2")
        kwargs = {"Bucket": settings.s3_bucket}
        if settings.s3_prefix:
            kwargs["Prefix"] = settings.s3_prefix
        for page in paginator.paginate(**kwargs):
            for obj in page.get("Contents", []):
                key: str = obj["Key"]
                if key.lower().endswith(".html"):
                    yield obj

    def _download(self, key: str) -> Path:
        local = self.local_root / self._safe_relative(key)
        local.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(settings.s3_bucket, key, str(local))
        return local

    def _remove_local(self, rel_local_path: str):
        p = Path(settings.data_dir) / rel_local_path
        try:
            if p.exists():
                p.unlink()
        except Exception:
            logger.exception("删除本地文件失败：%s", p)

    def _safe_relative(self, key: str) -> str:
        if settings.s3_prefix and key.startswith(settings.s3_prefix):
            return key[len(settings.s3_prefix):]
        return key

    def _folder_from_key(self, key: str) -> str:
        rel = self._safe_relative(key)
        parts = rel.split("/")
        return parts[-2] if len(parts) >= 2 else ""
