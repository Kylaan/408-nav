"""408 学科分类的唯一事实源。

category（细类别，由 analyzer 产生）→ subject（四大科目）是确定的静态映射，
前后端都从这里派生，新增/调整分类只改这一个文件，不动数据库。
"""

# 顺序即落地页四张主卡的展示顺序
SUBJECTS = [
    {
        "key": "co",
        "title": "计算机组成原理",
        "short": "计组",
        "grad": "from-indigo-500 to-purple-500",
        "c1": "#6366f1", "c2": "#a855f7", "rgb": "99 102 241",
        # lucide: cpu
        "icon": (
            '<rect x="4" y="4" width="16" height="16" rx="2"/>'
            '<rect x="9" y="9" width="6" height="6"/>'
            '<path d="M9 2v2M15 2v2M9 20v2M15 20v2M2 9h2M2 15h2M20 9h2M20 15h2"/>'
        ),
        "categories": [
            "数据表示与运算", "存储系统", "指令系统",
            "中央处理器", "总线", "输入输出系统",
        ],
    },
    {
        "key": "os",
        "title": "操作系统",
        "short": "OS",
        "grad": "from-emerald-500 to-teal-500",
        "c1": "#10b981", "c2": "#14b8a6", "rgb": "16 185 129",
        # lucide: layers
        "icon": (
            '<path d="m12 2 9 5-9 5-9-5 9-5z"/>'
            '<path d="m3 12 9 5 9-5"/>'
            '<path d="m3 17 9 5 9-5"/>'
        ),
        "categories": [
            "进程与线程", "进程同步", "内存管理", "文件系统", "设备管理",
        ],
    },
    {
        "key": "ds",
        "title": "数据结构",
        "short": "数据结构",
        "grad": "from-amber-500 to-orange-500",
        "c1": "#f59e0b", "c2": "#f97316", "rgb": "245 158 11",
        # lucide: git-fork / tree
        "icon": (
            '<circle cx="12" cy="5" r="2.5"/>'
            '<circle cx="6" cy="19" r="2.5"/>'
            '<circle cx="18" cy="19" r="2.5"/>'
            '<path d="M12 7.5v3M12 10.5 6 16.5M12 10.5l6 6"/>'
        ),
        "categories": [
            "线性表", "栈与队列", "树与二叉树", "图", "查找", "排序",
        ],
    },
    {
        "key": "net",
        "title": "计算机网络",
        "short": "计网",
        "grad": "from-sky-500 to-blue-500",
        "c1": "#0ea5e9", "c2": "#3b82f6", "rgb": "14 165 233",
        # lucide: globe
        "icon": (
            '<circle cx="12" cy="12" r="10"/>'
            '<path d="M2 12h20"/>'
            '<path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>'
        ),
        "categories": [
            "物理层", "数据链路层", "网络层", "传输层", "应用层",
        ],
    },
]

OTHER_KEY = "other"
ALL_KEY = "all"

# 主页 / 全部 / 其他 用的"中性"色系，刻意区别于四科（玫红 rose→fuchsia）
HOME_ACCENT = {"c1": "#f43f5e", "c2": "#d946ef", "rgb": "244 63 94"}

SUBJECT_BY_KEY = {s["key"]: s for s in SUBJECTS}


def accent_for(subject_key: str) -> dict:
    """学科页取该科色系；all/other/未知一律用主页中性色系。"""
    s = SUBJECT_BY_KEY.get(subject_key)
    if s:
        return {"c1": s["c1"], "c2": s["c2"], "rgb": s["rgb"]}
    return HOME_ACCENT

# category → subject_key 反查表
_CATEGORY_TO_SUBJECT = {
    cat: s["key"] for s in SUBJECTS for cat in s["categories"]
}

# 路径/文件夹里出现这些词即可判定学科——当 category 没命中映射时的兜底。
# 例如「计算机系统概述」同时是计组与 OS 的第一章章名，靠所在文件夹（操作系统/…）区分。
# 先匹配更具体的复合词，避免「网络」误伤等情况。
_SUBJECT_PATH_HINTS = [
    ("co", ("计算机组成", "组成原理", "计组")),
    ("net", ("计算机网络", "计网")),
    ("os", ("操作系统",)),
    ("ds", ("数据结构",)),
]


def subject_from_path(rel_path: str) -> str:
    """按相对路径的顶层文件夹判定学科——目录即事实源。

    你的库结构是 <科目>/<章节>/<文件>，顶层文件夹（如「操作系统」）直接决定归属；
    大模型给出的 category 不参与路由，只作 tag 参考。判不出才归 'other'。
    """
    parts = [p for p in (rel_path or "").replace("\\", "/").split("/") if p]
    top = parts[0] if parts else ""
    for subject_key, hints in _SUBJECT_PATH_HINTS:
        if any(h in top for h in hints):
            return subject_key
    return OTHER_KEY


def subject_of(category: str, path: str = "") -> str:
    """兼容旧用法：先按 category 命中映射，再回退到路径顶层文件夹。"""
    key = _CATEGORY_TO_SUBJECT.get((category or "").strip())
    if key:
        return key
    return subject_from_path(path)
