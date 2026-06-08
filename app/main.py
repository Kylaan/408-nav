import json
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from .config import settings
from .db import Database
from .s3_watcher import S3Watcher
from .taxonomy import (
    ALL_KEY, HOME_ACCENT, OTHER_KEY, SUBJECTS, SUBJECT_BY_KEY,
    accent_for, subject_from_path,
)
from .wall import MESSAGE_KINDS, WallStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
logger = logging.getLogger("nav")

db = Database(str(Path(settings.data_dir) / "nav.db"))
watcher = S3Watcher(db)
wall = WallStore(str(Path(settings.data_dir) / "messages.db"))
scheduler = BackgroundScheduler(timezone="UTC")
security = HTTPBasic(auto_error=True)


def require_admin(credentials: HTTPBasicCredentials = Depends(security)) -> bool:
    """留言墙管理端的 Basic Auth。admin_password 留空则整个管理端禁用。"""
    if not settings.admin_password:
        raise HTTPException(503, "管理端未启用：请在 .env 设置 ADMIN_PASSWORD")
    ok_user = secrets.compare_digest(credentials.username, settings.admin_user)
    ok_pw = secrets.compare_digest(credentials.password, settings.admin_password)
    if not (ok_user and ok_pw):
        raise HTTPException(
            401, "账号或密码错误", headers={"WWW-Authenticate": "Basic"}
        )
    return True


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else ""


def _msg_view(row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "kind_label": MESSAGE_KINDS.get(row["kind"], "其他"),
        "body": row["body"],
        "contact": row["contact"] or "",
        "status": row["status"],
        "created_at": row["created_at"],
    }


class MessageIn(BaseModel):
    kind: str = "other"
    body: str = ""
    contact: str | None = ""
    website: str | None = ""  # 蜜罐：真人不会填，机器人会


def _safe_scan():
    try:
        watcher.scan()
    except Exception:
        logger.exception("定时扫描失败")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动时先扫一次（后台线程，不阻塞 HTTP）
    scheduler.add_job(_safe_scan, "date", id="initial-scan")
    scheduler.add_job(
        _safe_scan,
        "interval",
        seconds=settings.scan_interval_seconds,
        id="periodic-scan",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(title="408 Nav", lifespan=lifespan)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _rel_key(key: str) -> str:
    """去掉 S3_PREFIX，得到 <科目>/<章节>/<文件> 形式的相对路径。"""
    prefix = (settings.s3_prefix or "").strip("/")
    k = (key or "").strip("/")
    if prefix and (k == prefix or k.startswith(prefix + "/")):
        k = k[len(prefix):].strip("/")
    return k


def _enrich(row) -> dict:
    item = dict(row)
    try:
        item["tags"] = json.loads(row["tags"]) if row["tags"] else []
    except Exception:
        item["tags"] = []
    item["title_display"] = item.get("title") or Path(item["key"]).stem
    # 目录即事实源：学科按顶层文件夹路由，章节用所在文件夹分组；
    # 大模型给的 category 不参与路由，只并入 tags 作参考。
    ai_category = (item.get("category") or "").strip()
    if ai_category and ai_category not in item["tags"]:
        item["tags"] = [ai_category, *item["tags"]]
    item["category_display"] = item.get("folder") or "其他"
    item["subject_key"] = subject_from_path(_rel_key(item.get("key", "")))
    item["view_url"] = "/view/" + quote(item["key"], safe="")
    return item


def _group(items):
    """按 category_display 分组；出现频率高的类别排前面，类别内按标题。"""
    groups: dict[str, list[dict]] = {}
    for item in items:
        groups.setdefault(item["category_display"], []).append(item)
    for items_in_cat in groups.values():
        items_in_cat.sort(key=lambda it: it["title_display"])
    return sorted(groups.items(), key=lambda x: (-len(x[1]), x[0]))


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    items = [_enrich(r) for r in db.list_all()]

    counts: dict[str, int] = {}
    cats_seen: dict[str, set] = {}
    for it in items:
        sk = it["subject_key"]
        counts[sk] = counts.get(sk, 0) + 1
        cats_seen.setdefault(sk, set()).add(it["category_display"])

    subjects = []
    for s in SUBJECTS:
        # 展示该科目下实际存在的章节文件夹（你的目录），而非固定大纲
        present = sorted(cats_seen.get(s["key"], set()))
        subjects.append({**s, "count": counts.get(s["key"], 0), "cats_present": present})

    return templates.TemplateResponse(
        "landing.html",
        {
            "request": request,
            "subjects": subjects,
            "total": len(items),
            "other_count": counts.get(OTHER_KEY, 0),
            "accent": HOME_ACCENT,
            "site_title": settings.site_title,
            "site_subtitle": settings.site_subtitle,
            "scan_interval": settings.scan_interval_seconds,
        },
    )


@app.get("/s/{subject}", response_class=HTMLResponse)
def subject_page(request: Request, subject: str):
    items = [_enrich(r) for r in db.list_all()]

    if subject == ALL_KEY:
        selected = items
        page_title = "全部动画"
    elif subject == OTHER_KEY:
        selected = [it for it in items if it["subject_key"] == OTHER_KEY]
        page_title = "其他"
    elif subject in SUBJECT_BY_KEY:
        selected = [it for it in items if it["subject_key"] == subject]
        page_title = SUBJECT_BY_KEY[subject]["title"]
    else:
        raise HTTPException(404, "未知科目")

    return templates.TemplateResponse(
        "subject.html",
        {
            "request": request,
            "groups": _group(selected),
            "total": len(selected),
            "subject_key": subject,
            "page_title": page_title,
            "accent": accent_for(subject),
            "site_title": settings.site_title,
            "scan_interval": settings.scan_interval_seconds,
        },
    )


@app.get("/view/{key:path}")
def view(key: str):
    row = db.get(key)
    if not row:
        raise HTTPException(404, "未找到该动画")
    local = Path(settings.data_dir) / row["local_path"]
    if not local.exists():
        raise HTTPException(404, "本地文件缺失，等待下一次扫描")
    return FileResponse(local, media_type="text/html; charset=utf-8")


@app.post("/api/scan")
def trigger_scan():
    return JSONResponse(watcher.scan())


@app.get("/api/items")
def items():
    out = []
    for r in db.list_all():
        d = dict(r)
        try:
            d["tags"] = json.loads(r["tags"]) if r["tags"] else []
        except Exception:
            d["tags"] = []
        out.append(d)
    return out


def _render_wall(request: Request, rows, admin: bool):
    return templates.TemplateResponse(
        "wall.html",
        {
            "request": request,
            "messages": [_msg_view(r) for r in rows],
            "kinds": MESSAGE_KINDS,
            "admin": admin,
            "accent": HOME_ACCENT,
            "site_title": settings.site_title,
            "max_len": settings.wall_max_len,
        },
    )


@app.get("/wall", response_class=HTMLResponse)
def wall_page(request: Request):
    return _render_wall(request, wall.list_public(), admin=False)


@app.get("/wall/admin", response_class=HTMLResponse)
def wall_admin(request: Request, _: bool = Depends(require_admin)):
    return _render_wall(request, wall.list_all(), admin=True)


@app.post("/api/messages")
def post_message(request: Request, msg: MessageIn):
    # 蜜罐命中：假装成功，不入库
    if (msg.website or "").strip():
        return {"ok": True}

    body = (msg.body or "").strip()
    if not body:
        raise HTTPException(400, "留言不能为空")
    if len(body) > settings.wall_max_len:
        raise HTTPException(400, f"留言过长（不超过 {settings.wall_max_len} 字）")

    ip = _client_ip(request)
    if wall.count_recent_by_ip(ip, settings.wall_rate_window_seconds) >= settings.wall_rate_max:
        raise HTTPException(429, "留言太频繁，请稍后再试")

    kind = msg.kind if msg.kind in MESSAGE_KINDS else "other"
    contact = (msg.contact or "").strip()[:100]
    ua = request.headers.get("user-agent", "")[:300]
    mid = wall.add(kind=kind, body=body, contact=contact, ip=ip, ua=ua)
    logger.info("新留言 #%d [%s] ip=%s", mid, kind, ip)
    return {"ok": True, "id": mid}


@app.post("/api/messages/{mid}/hide")
def hide_message(mid: int, _: bool = Depends(require_admin)):
    wall.set_status(mid, "hidden")
    return {"ok": True}


@app.post("/api/messages/{mid}/show")
def show_message(mid: int, _: bool = Depends(require_admin)):
    wall.set_status(mid, "public")
    return {"ok": True}


@app.delete("/api/messages/{mid}")
def delete_message(mid: int, _: bool = Depends(require_admin)):
    wall.delete(mid)
    return {"ok": True}


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/debug/s3")
def debug_s3(max_keys: int = 30):
    """诊断：返回 endpoint/bucket/prefix 及前 max_keys 个对象 key（用于排查为何扫描结果为空）。"""
    out: dict = {
        "endpoint": settings.s3_endpoint_url,
        "bucket": settings.s3_bucket,
        "prefix": settings.s3_prefix,
        "region": settings.s3_region,
    }
    try:
        r = watcher.client.list_objects_v2(
            Bucket=settings.s3_bucket,
            Prefix=settings.s3_prefix,
            MaxKeys=max_keys,
        )
        out["prefixed_count"] = r.get("KeyCount", 0)
        out["prefixed_sample"] = [
            {"key": o["Key"], "size": o["Size"], "is_html": o["Key"].lower().endswith(".html")}
            for o in r.get("Contents", [])
        ]
    except Exception as e:
        out["prefixed_error"] = f"{type(e).__name__}: {e}"

    try:
        r2 = watcher.client.list_objects_v2(Bucket=settings.s3_bucket, MaxKeys=max_keys)
        out["root_count"] = r2.get("KeyCount", 0)
        out["root_sample"] = [o["Key"] for o in r2.get("Contents", [])]
    except Exception as e:
        out["root_error"] = f"{type(e).__name__}: {e}"

    try:
        buckets = watcher.client.list_buckets()
        out["buckets"] = [b["Name"] for b in buckets.get("Buckets", [])]
    except Exception as e:
        out["buckets_error"] = f"{type(e).__name__}: {e}"

    return out
