import json
import logging
import re
from pathlib import Path
from typing import Optional

import httpx

from .config import settings

logger = logging.getLogger(__name__)

# 408 知识体系，给 DeepSeek 作为候选 category 列表
CATEGORIES = [
    # 计算机组成原理
    "数据表示与运算", "存储系统", "指令系统", "中央处理器", "总线", "输入输出系统",
    # 操作系统
    "进程与线程", "进程同步", "内存管理", "文件系统", "设备管理",
    # 数据结构
    "线性表", "栈与队列", "树与二叉树", "图", "查找", "排序",
    # 计算机网络
    "物理层", "数据链路层", "网络层", "传输层", "应用层",
    "其他",
]

SYSTEM_PROMPT = (
    "你是计算机考研 408 知识图谱整理助手。\n"
    "用户会给你一个 HTML 可视化动画的文件名、所在文件夹与去掉 script/style 后的源码片段，"
    "请判断这个动画演示的核心知识点属于 408 哪一块，并生成简洁的中文标题与不超过 60 字的中文摘要。\n"
    f"category 字段必须严格从下列集合中选一个：{', '.join(CATEGORIES)}。\n"
    "tags 字段给出 2-5 个简短的中文关键词（不要加 # 号）。\n"
    "严格只输出一个 JSON 对象，字段：title (string), category (string), summary (string), tags (string[])。"
)


def _extract_snippet(html_path: Path, limit: int = 8000) -> str:
    try:
        text = html_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    # 去掉脚本/样式/注释，留下结构与可见文本，便于模型理解可视化主题
    text = re.sub(r"<script[\s\S]*?</script>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<style[\s\S]*?</style>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<!--[\s\S]*?-->", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def analyze_html(key: str, folder: str, local_path: Path) -> dict:
    """Return {title, category, summary, tags}. Never raises — falls back on error."""
    fallback = _fallback(key, folder)
    if not settings.deepseek_api_key:
        logger.info("DEEPSEEK_API_KEY 未配置，使用文件夹/文件名回退：%s", key)
        return fallback

    snippet = _extract_snippet(local_path)
    user_prompt = (
        f"文件名: {Path(key).name}\n"
        f"所在文件夹: {folder or '(根目录)'}\n"
        f"HTML 节选(已去除 script/style):\n```\n{snippet}\n```"
    )

    payload = {
        "model": settings.deepseek_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }

    try:
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(
                f"{settings.deepseek_api_base.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
    except Exception:
        logger.exception("DeepSeek 调用失败，回退为文件夹分类：%s", key)
        return fallback

    return {
        "title": (parsed.get("title") or fallback["title"]).strip(),
        "category": (parsed.get("category") or fallback["category"]).strip(),
        "summary": (parsed.get("summary") or "").strip(),
        "tags": [str(t).strip().lstrip("#") for t in (parsed.get("tags") or []) if str(t).strip()],
    }


def _fallback(key: str, folder: str) -> dict:
    return {
        "title": Path(key).stem,
        "category": folder or "其他",
        "summary": "",
        "tags": [folder] if folder else [],
    }
