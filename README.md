# 408 知识可视化导航（408-nav）

> 把散落在 Obsidian 笔记库里的 HTML 可视化动画，自动汇成一个按 **408 四大科目**分类的在线导航站。
> 你只管在 Obsidian 里写动画、同步到 NAS，剩下的——抓取、分类、去重、上架——全自动。

一个自托管的小服务：它持续监听一个 **S3 兼容对象存储**（你 NAS 上的 Obsidian 库），自动挑出其中的 `.html` 动画，下载到本地、用大模型归类，再以一个精致的导航网站把这些动画挂出来在线播放。附带一个留言墙 / 许愿墙收集反馈。

---

## ✨ 项目特色

- **🔄 增量同步，零干预**
  后台定时（默认每 5 分钟）扫描 S3 桶，只下载**新增/变更**的文件；桶里删掉的，本地与数据库也自动清理。基于 `(size, last_modified)` 判断变化，省流量。

- **🧬 内容去重（对混乱的桶免疫）**
  同一个动画因为同步工具（如 Obsidian Remotely Save）不传播删除/重命名，常在桶里留下多份副本。本服务按**内容指纹（MD5）**分组，每组只展示一个「最规范」的版本（优先深路径、剔除 ` 1` 这类冲突副本），前端始终一个动画一张卡。

- **🤖 AI 自动分类**
  调用 DeepSeek 读取动画内容，为每个动画生成**中文标题、所属知识点、摘要、标签**，并严格归入 408 知识体系。没配 API Key 也能跑——自动回退为「文件夹名作分类、文件名作标题」。**仅对去重后的代表文件、且仅在内容变化时**调用，几乎不产生重复开销。

- **🎯 四科目入口导航 + 配色主题**
  首页四个大入口卡——**计算机组成原理 / 操作系统 / 数据结构 / 计算机网络**，各自一套渐变色系；点进学科页后整页都"染"上该科色彩。首页与「全部 / 其他」用区别于四科的玫红色系，层级一眼可辨。

- **💬 留言墙 / 许愿墙**
  访客可留言提问或"求动画"，公开展示。带蜜罐 + 按 IP 限流 + 长度限制 + 纯文本渲染（防 XSS）；管理后台 `/wall/admin` 走 Basic Auth，可隐藏/删除。

- **🌗 精致前端**
  Tailwind + 深色模式（跟随系统、记忆偏好）、实时搜索、类别筛选、`Ctrl/Cmd+K` 聚焦搜索、手动触发扫描按钮。无需构建步骤（CDN 引入）。

- **📦 一键部署**
  单容器 Docker，SQLite 持久化，自带健康检查；外网由宿主机 Nginx 反代，容器只监听本地回环。

---

## 🏗️ 工作原理

```
                         ┌─────────────────────────────────────────────┐
   Obsidian 库           │              408-nav 容器 (FastAPI)          │
   (Remotely Save) ──▶  │                                             │
        │   S3兼容端点   │  APScheduler 定时任务 ──▶ S3Watcher.scan()  │
        ▼                │     │                                       │
   ┌──────────┐          │     ├─ list_objects（增量：比对 size/mtime） │
   │  S3 桶    │ ◀──────┼─────┤─ 下载变更的 .html → /data/animations   │
   │ obsidian │          │     ├─ MD5 去重，选出每组 canonical          │
   └──────────┘          │     ├─ DeepSeek 分类（仅 canonical & 变更）  │
                         │     └─ 写入 SQLite (nav.db)                 │
                         │                                             │
   浏览器  ◀──── Nginx ──┼──▶ 路由：/  ·  /s/{科目}  ·  /view/{key}    │
                         │          /wall  ·  /wall/admin              │
                         └─────────────────────────────────────────────┘
```

1. **抓取**：定时列出桶内（可限定前缀）所有 `.html`，对比数据库里的 `size`/`last_modified`，只处理有变化的。
2. **去重**：对下载的文件算 MD5，相同内容的多个 key 归一组，按规则（非冲突副本 → 路径越深 → key 越短）选出代表，其余标记隐藏。
3. **分类**：把代表文件去掉 `script/style` 的片段喂给 DeepSeek，得到标题/分类/摘要/标签；失败或未配置则回退。
4. **上架**：数据落 SQLite，前端按"细类别 → 四大科目"的静态映射分组展示，点击在新标签页播放原始 HTML。

---

## 🧱 技术栈

| 层 | 选型 |
|---|---|
| Web 框架 | FastAPI + Uvicorn |
| 模板 | Jinja2（服务端渲染）+ Tailwind CDN |
| 存储 | SQLite（`nav.db` 动画索引、`messages.db` 留言） |
| 对象存储客户端 | boto3（S3v4 签名、path-style 寻址） |
| 定时任务 | APScheduler |
| AI | DeepSeek Chat API（可选） |
| 部署 | Docker / docker-compose + 宿主机 Nginx 反代 |

---

## 📁 目录结构

```
.
├── app/
│   ├── main.py          # FastAPI 应用、所有路由、Basic Auth
│   ├── config.py        # pydantic-settings 读取 .env
│   ├── s3_watcher.py    # S3 增量扫描 / 下载 / 去重 / 清理
│   ├── analyzer.py      # DeepSeek 分类（含回退逻辑）
│   ├── db.py            # 动画索引数据库 (nav.db)
│   ├── wall.py          # 留言墙数据库 (messages.db)
│   ├── taxonomy.py      # 四科目 ↔ 细类别映射 + 配色（唯一事实源）
│   └── templates/
│       ├── landing.html # 首页：四科入口
│       ├── subject.html # 学科页：按类别分组的动画网格
│       └── wall.html    # 留言墙（含管理模式）
├── data/                # 持久化卷（挂载到容器 /data）
│   ├── animations/      # 下载的 HTML 动画
│   ├── nav.db
│   └── messages.db
├── docker-compose.yml
├── Dockerfile
├── nginx.conf.example   # 宝塔/Nginx 反代示例
├── requirements.txt
├── .env.example
└── README.md
```

---

## 🚀 快速开始

### 1. 准备配置

```bash
cp .env.example .env
# 编辑 .env，至少填好 S3 连接信息；建议设置 ADMIN_PASSWORD
```

### 2. 启动

```bash
docker compose build
docker compose up -d
```

服务在容器内监听 `8000`，compose 已映射到宿主机 **`127.0.0.1:8088`**（仅本机，外网交给 Nginx）。

### 3. 反向代理

参考 `nginx.conf.example`，在宝塔「网站 → 反向代理 / 配置文件」里把域名转发到 `http://127.0.0.1:8088`。

> 安全建议：把诊断接口 `/api/debug/` 限制为 `allow 127.0.0.1; deny all;`（会回显存储端信息）。`/api/scan` 若想让页面上的刷新按钮可用，需对外放行（它只是触发同步，开销可控）。

### 4. 访问

| 页面 | 地址 |
|---|---|
| 首页（四科入口） | `/` |
| 学科页 | `/s/co` · `/s/os` · `/s/ds` · `/s/net` · `/s/all` · `/s/other` |
| 播放动画 | `/view/{s3-key}` |
| 留言墙 | `/wall` |
| 留言墙管理 | `/wall/admin`（Basic Auth） |
| 健康检查 | `/healthz` |

---

## ⚙️ 配置项（.env）

| 变量 | 说明 | 默认 |
|---|---|---|
| `S3_ENDPOINT_URL` | S3 兼容端点（NAS / MinIO / 群晖等） | — |
| `S3_REGION` | 区域 | `us-east-1` |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | 访问凭据 | — |
| `S3_BUCKET` | 桶名 | — |
| `S3_PREFIX` | 只扫此前缀；留空扫全桶 | 空 |
| `DEEPSEEK_API_KEY` | DeepSeek Key；留空则不调用、走回退 | 空 |
| `DEEPSEEK_API_BASE` / `DEEPSEEK_MODEL` | API 地址 / 模型 | `https://api.deepseek.com` / `deepseek-chat` |
| `SCAN_INTERVAL_SECONDS` | 扫描间隔（秒） | `300` |
| `DATA_DIR` | 容器内持久化目录 | `/data` |
| `SITE_TITLE` / `SITE_SUBTITLE` | 站点文案 | — |
| `ADMIN_USER` / `ADMIN_PASSWORD` | 留言墙后台 Basic Auth；密码留空则后台禁用 | `admin` / 空 |
| `WALL_MAX_LEN` | 单条留言最大字数 | `2000` |
| `WALL_RATE_WINDOW_SECONDS` / `WALL_RATE_MAX` | 每 IP 限流窗口 / 上限 | `60` / `3` |

---

## 🗂️ 科目分类体系

`app/taxonomy.py` 是分类与配色的**唯一事实源**，细类别由 AI 产出后按下表自动归科（不在表内的归「其他」）：

| 科目 | 配色 | 细类别 |
|---|---|---|
| 计算机组成原理 | 靛蓝 → 紫 | 数据表示与运算 / 存储系统 / 指令系统 / 中央处理器 / 总线 / 输入输出系统 |
| 操作系统 | 翠绿 → 青 | 进程与线程 / 进程同步 / 内存管理 / 文件系统 / 设备管理 |
| 数据结构 | 琥珀 → 橙 | 线性表 / 栈与队列 / 树与二叉树 / 图 / 查找 / 排序 |
| 计算机网络 | 天蓝 → 蓝 | 物理层 / 数据链路层 / 网络层 / 传输层 / 应用层 |

> 调整分类或配色只改这一个文件，前后端自动跟随，无需改数据库。

---

## 🔌 接口一览

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| `GET` | `/` `/s/{subject}` `/view/{key}` `/wall` | — | 页面 |
| `POST` | `/api/scan` | —（建议反代限制） | 立即触发一次扫描 |
| `GET` | `/api/items` | — | 全部动画（JSON） |
| `POST` | `/api/messages` | —（蜜罐+限流） | 提交留言 |
| `GET` | `/wall/admin` | Basic Auth | 留言管理页 |
| `POST` | `/api/messages/{id}/hide` `/show` | Basic Auth | 隐藏 / 恢复 |
| `DELETE` | `/api/messages/{id}` | Basic Auth | 删除 |
| `GET` | `/healthz` | — | 健康检查 |
| `GET` | `/api/debug/s3` | 建议反代限本机 | 诊断 S3 连接与对象采样 |

---

## 🧹 维护：清理桶里的重复

应用层去重保证了**前端不显示**重复，但桶里的冗余副本依然占空间。**Obsidian Remotely Save 不会传播你本地的删除/重命名**，因此建议定期用 `rclone` 把本地结构镜像到桶（带删除）：

```bash
# 先 dry-run 确认会删什么
rclone sync "本地/Vault/计算机基础" 远端:obsidian/计算机基础 --dry-run -v
# 确认无误后正式执行
rclone sync "本地/Vault/计算机基础" 远端:obsidian/计算机基础 -v
```

> rclone 远端需配置为 S3 类型、`force_path_style = true`（与本服务一致）。镜像后下次扫描会自动清掉桶里已删除对象对应的本地文件与数据库记录。

---

## ❓ 说明与注意

- **是否每次扫描都烧 token？** 不会。后台扫描走进程内函数（不经 HTTP），稳态下只做一次列目录对账；DeepSeek 仅在有新增/变更的代表文件时才调用。首次部署后会有一次性的回填扫描（为旧记录补内容指纹）。
- **限流按 IP**，IP 取自 `X-Forwarded-For`（已开启 `--proxy-headers`）。若前面再叠 Cloudflare 等，请继续透传真实 IP。
- **凭据安全**：`.env` 含明文密钥，已被 `.dockerignore` 排除；若纳入 Git 记得加入忽略。
- **留言安全**：服务端模板自动转义，留言以纯文本展示，不执行其中的 HTML/JS。

---

## 📄 License

个人项目，按需自取。
