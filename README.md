# ETF基金轮动回测项目

这是一个基于 ETF 日线数据的轮动策略项目，包含数据下载、回测、每日调仓信号、飞书推送、雪球组合同步和前端看板。

## 目录结构

- `src/`：核心 Python 代码。
- `scripts/`：Windows 批处理启动脚本。
- `cache/`：ETF 历史行情数据缓存。
- `results/`：回测结果、调仓记录、信号结果。
- `dashboards/etf_rotation_dashboard/`：ETF 专用前端看板。
- `docs/`：策略、定时任务、雪球适配等说明文档。
- `config/`：本地私有配置，只建议保留模板文件给朋友。

## 快速运行

本机项目目录：

```powershell
E:\meng\软件安装\ETF轮动脚本\ETF基金轮动回测_发送朋友版\ETF基金轮动回测_发送朋友版
```

已为本机创建虚拟环境：

```powershell
.\.venv\Scripts\python.exe
```

1. 安装依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

2. 重新下载数据并回测：

```powershell
.\.venv\Scripts\python.exe .\src\run_all.py --no-dashboard --dry-run
```

3. 只生成 ETF 前端看板数据：

```powershell
.\.venv\Scripts\python.exe .\dashboards\etf_rotation_dashboard\build_dashboard.py
```

4. 打开前端看板：

```powershell
start .\dashboards\etf_rotation_dashboard\index.html
```

5. 启动带登录保护的 Web 看板：

```powershell
.\一键启动看板.bat
```

访问 `http://127.0.0.1:8000`，默认账号和密码均为 `admin`。登录后打开 `/change-password` 修改密码；不支持注册账户。

## 飞书和雪球

如果只看回测和前端看板，不需要配置 cookie。  
如果要正式推送飞书或同步雪球组合，需要自己在 `config/` 下配置：

- `feishu_webhook.txt`
- `xueqiu_config.json`
- `xueqiu_cookie.txt`

这些文件包含隐私信息，不应放进对外压缩包。
