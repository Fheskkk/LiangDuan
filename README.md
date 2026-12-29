# 两端

给自己和自己的 agent 用的项目管理平台。人在两端审：确认意图、验收结果；中间由 agent 通过 MCP 干活。

第一个可部署版本（v0.1）已经能跑通核心闭环：

1. 浏览器打开，粘贴管理员钥匙
2. 建项目，丢一条现象
3. 接入页建一个 Token，交给本机的 Claude Code
4. agent 通过 MCP 读工作项、拆任务、向你提问
5. 你在网页上回答
6. agent 提交结果，附上测试通过的标签和截图
7. 你在网页上验收

另外已有：项目文档（wiki）、全局提问规则、指标、事件流、归档与彻底删除。

还没有：规则自动沉淀建议、复盘、附件的 HTTP 直传、数据库迁移工具。

## 部署

需要 Docker 和 Docker Compose。设计上是单进程 + 一个 Postgres，放在你现有的服务器上，挂在已有的反向代理后面。

```bash
git clone <仓库地址> liangduan && cd liangduan
cp .env.example .env
make token   # 生成管理员钥匙，填到 ADMIN_TOKEN
make token   # 再生成一个，填到 POSTGRES_PASSWORD
vi .env      # 顺便把 PUBLIC_URL 改成你实际访问的地址
make deploy
```

打开 `https://你的地址`，粘贴管理员钥匙即可。

反向代理只开 HTTPS，并把请求转到 `127.0.0.1:8000`。以 Caddy 为例：

```
pm.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

管理员钥匙等于你的全部权限。只走 HTTPS，不要写进网址或截图；换钥匙就是改 `.env` 再 `make deploy`。

## 不是 Linux 可以吗

可以。应用跑在 Docker 容器里，宿主机只负责运行 Docker，所以 Linux、Windows、macOS 都行。推荐 Linux 服务器，因为可以直接用 `make`，也方便挂在已有的反向代理后面。

| 宿主机 | 前提 | 怎么部署 |
|---|---|---|
| Linux（推荐） | Docker + Compose 插件 | 按上面的步骤用 `make` |
| Windows / macOS | Docker Desktop | 不能用 `make`，改用下面的等价命令 |

两种情况的数据都放在 Docker 的命名卷里，重启、重建容器不会丢；只有执行 `docker compose down -v` 才会删掉。

Windows PowerShell 的等价命令（macOS 把 `Copy-Item` 换成 `cp`、`notepad` 换成任意编辑器即可）：

```powershell
Copy-Item .env.example .env
python -c "import secrets; print('ld_' + secrets.token_hex(24))"   # 运行两次：一次填 ADMIN_TOKEN，一次填 POSTGRES_PASSWORD
notepad .env                                                         # 顺便改 PUBLIC_URL
docker compose up -d --build
docker compose logs -f app
```

以后换钥匙、改地址：改 `.env`，再执行一次 `docker compose up -d --build`。

## 接入 agent

接入页会直接给出命令。以 Claude Code 为例：

```bash
claude mcp add --transport http liangduan https://你的地址/mcp \
  --header "Authorization: Bearer ld_agt_xxx"
```

Token 按项目授权，分只读和读写两档。原文只显示一次，丢了就撤销重建。

agent 通常是定时启动的：开机 → `get_project_context` 看全局 → 对执行中的工作项干活 → 遇到分叉就 `ask_question` 然后结束 → 下次启动再读你的回答。做完后用 `submit_result` 提交，`checks` 里如实填写测试、Lint 等检查项。平台原样显示这些标签，不重跑：看板卡片上最多显示三个，没通过的排前面，其余折成「+N」；详情里显示全部。

期望、不要碰、提交说明、提问和项目文档都可以写 Markdown（标题、嵌套列表、表格、代码块、引用），看板会直接渲染；直接粘贴的纯文本，换行也会保留，不会被并成一段。

接口的完整定义在《两端-后端设计-v3.pdf》，MCP 服务启动时也会把流程说明发给 agent。

## 本机开发与测试

```bash
python3 -m pip install -r requirements.txt pgserver pytest httpx
make test
```

测试用 pgserver 起一个内嵌 Postgres，并真实启动服务，覆盖：管理员钥匙、Token 鉴权、工作项全流程、打回、取消、文档、规则、附件、事件流、指标。

看板的 Markdown 渲染另有一条检查，不需要起服务：

```bash
python3 -m pip install playwright && python3 -m playwright install chromium
python3 scripts/md_check.py
```

```bash
export ADMIN_TOKEN=ld_admin_dev DATABASE_URL=postgresql://... DATA_DIR=./data
uvicorn app.main:app --reload
```

## 目录

```
app/
  main.py        入口：/api、/mcp、/static
  api.py         Web 端 REST
  mcp_tools.py   MCP 工具
  service.py     状态机与业务逻辑（REST 和 MCP 共用）
  events.py      事件流
  auth.py        两种钥匙
  metrics.py     八个指标
  static/        页面
db/schema.sql    建表语句，首次启动自动执行
tests/           pytest
scripts/         开发用脚本：界面冒烟、Markdown 渲染检查
```

改状态机的规则只改 `service.py`，两边会同时生效。每次改数据的动作写恰好一条事件；读操作只写运行日志。

## 许可证

MIT，全文见 `LICENSE`。
