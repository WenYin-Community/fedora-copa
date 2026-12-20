# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 概述

`copa` 是 Fedora / DNF5 生态的 Copr 包助手，提供类似 Arch 上 `paru`/`yay` 的搜索安装体验。支持 5 种包源：Fedora 官方、RPM Fusion、Terra、Copr、openSUSE OBS。

## 常用命令

```bash
# 安装开发依赖（editable）
pip install --user -e ".[dev]"

# 测试
make test            # 等价 pytest tests/ -v
pytest tests/test_cli.py -v                          # 单个测试文件
pytest tests/test_cli.py::TestFilterByKeywords -v    # 单个测试类

# 检查
make lint            # ruff check . + mypy copa/
ruff check .         # 只跑 ruff（line-length=100, target py311）

# 构建
make build           # 从工作区生成源码 tarball 并构建 noarch RPM（本机需 rpm-build）
make build-srpm      # 构建 SRPM —— 会从 GitHub Releases 下载源码包，需先有同名 tag 且 Release 已生成
make clean           # 清理 build/ dist/ *.egg-info/ __pycache__
```

**发布流程（CI 驱动，勿手动）**：推送 `v*` tag → `ci.yml` 自动 lint+test → 构建 RPM/SRPM → 创建 GitHub Release → 触发 Copr 构建。见下方「发布与 CI」。

## 架构

```
copa/
├── cli.py           # argparse 入口 + main + 向后兼容导出
├── cli_helpers.py   # 共享 CLI helpers：_make_dnf、_search_local_repos、参数解析
├── ui.py            # ANSI 颜色常量
├── i18n.py          # locale 检测 + tr() 翻译
├── locales/
│   └── zh_CN.json   # 中文翻译资源
├── commands/
│   ├── __init__.py  # 命令导出
│   ├── search.py    # cmd_search + 关键词/正则过滤器
│   ├── install.py   # cmd_install + Copr/OBS 安装流 + _resolve_package_name
│   ├── repo.py      # cmd_repo（enable/disable/remove/list）
│   ├── list.py      # cmd_list
│   ├── info.py      # cmd_info
│   ├── query.py     # cmd_repoquery + cmd_provides
│   └── admin.py     # cmd_doctor + cmd_audit + cmd_remove
├── search.py        # SearchEngine：多后端聚合、风险评估、版本回退
├── dnf_backend.py   # DnfBackend：dnf5/dnf 子进程封装（不依赖 libdnf5 Python 绑定）
├── copr_backend.py  # CoprBackend：python-copr (copr.v3) API 封装 + 重试
├── obs_backend.py   # OBSBackend：openSUSE OBS XML API（httpx 同步）+ 重试
├── config.py        # Config dataclass、TOML 配置读写
├── state.py         # AppState dataclass、JSON 状态文件（记录 copa 启用的 repo）
└── utils.py         # get_dnf_binary()、confirm/read_input 提示、check_command_exists
```

### 数据流

1. 用户输入 → `cli.py`（argparse）→ 分发到 `copa/commands/*` 的 `cmd_*` 函数
2. `cmd_*` 初始化后端：`DnfBackend`、`CoprBackend`、`OBSBackend`
3. `SearchEngine` 聚合多后端结果
4. 安装流：搜索 → 选择 → 版本回退检查 → 启用 repo → 解析包名 → 确认 → `dnf install` → 保存状态

### 关键设计决策

- **并行搜索只发生在 `cmd_install`**：`commands/install.py` 用 `ThreadPoolExecutor(max_workers=2)` 同时搜索 Copr 和 OBS，各取前 10 条合并展示。`SearchEngine.search_all()` 本身是顺序执行，不要误以为并行在 search.py。
- **版本回退**：Copr（按 chroot）和 OBS（按 repo）最多回退 2 个版本，需显式风险警告 + 用户确认。
- **包名解析**：`_resolve_package_name()`（`commands/install.py`）在已启用的 repo 内搜索实际 RPM 名（project 名 ≠ 包名），找不到则回退 project 名，总会列出结果供选择。
- **失败/取消时保持 repo 启用**：不静默自动禁用，给用户显式 disable/remove 指令。
- **网络错误处理**：python-copr 库内部已对连接错误自动重试（`connection_attempts=3`）；`CoprBackend` 对 404/403 静默处理，对网络/其他 API 错误打印 stderr 警告后返回空结果（不静默、不崩溃）。OBS 各方法对网络错误返回空结果。
- **风险评估**：`_assess_copr_risk()` / `_assess_obs_risk()`（search.py）基于关键词与版本差距（gap=0 低、gap=1 中、gap>=2 高、无匹配则阻止）。
- **状态追踪**：`~/.local/share/copa/state.json` 记录 copa 启用的 repo 便于清理。
- **配置**：`~/.config/copa/config.toml` 控制搜索源开关、安装策略、默认 post-action。
- **后端隔离**：三个 Backend 类各自封装外部系统交互，无相互依赖。
- **子进程调用**：`DnfBackend` 调 `dnf5`/`dnf` CLI（`subprocess.run`），不用 libdnf5 Python 绑定。sudo 命令用 `capture_output=False` 让密码提示可见。
- **dnf5/dnf 兼容**：优先 dnf5（Fedora 41+ 默认），dnf 为旧系统回退（`get_dnf_binary()`）。关键差异：dnf5 用 `--repo`，dnf 用 `--repoid`，`DnfBackend._repo_flag` 自动选择。新增接受 `repo` 参数的方法必须用 `self._repo_flag`。
- **Copr repo 不默认锁版本**：`copa repo enable copr:...` 未指定 chroot 时必须把 `None` 传给 `dnf copr enable`，让 dnf 生成 `fedora-$releasever-$basearch`；只有用户显式指定 `--chroot` 或 Copr 版本 fallback 时才固定旧 chroot。不要在调用点用 `args.chroot or dnf.get_chroot()` 兜底。
- **noarch RPM 的 Python 依赖**：`rpm/copa.spec` 用 `%global __requires_exclude_from %{python3_sitelib}/` 跳过自动生成的 `python(abi)`/`python3.Xdist` 依赖，保留手写 `python3 >= 3.11`、`python3-copr`、`python3-httpx`、`(dnf5 or dnf)`；不要移除，否则包会写死构建机的 Python 版本。
- **安装锁定 NEVRA**：本地/Copr/OBS 安装使用选中 `Package.nevra` 调用 `dnf install`，避免 dnf 按包名从其他已启用仓库选更高版本；不要用 `--repo` 锁来源，它会限制依赖解析。
- **audit 覆盖系统仓库**：`cmd_audit` 合并 `state` 与系统实际启用的 Copr/OBS 仓库，不只审计 copa 自己启用过的仓库。
- **JSON 支持范围**：`search`/`info`/`list`/`repoquery`/`provides`/`doctor`/`audit`/`repo list` 支持 `--json`；`install`/`remove`/repo 变更操作不支持，`main` 会明确报错而不是静默忽略。
- **Copr 配置损坏降级**：`CoprBackend` 捕获 `CoprConfigException`，相关方法返回空结果，不让 `list`/`audit` 等纯本地命令崩溃。
- **`DnfBackend._run()`** 强制 `LANG=C`/`LC_ALL=C`，保证 `repoquery --info` 输出英文字段名（dnf5 默认本地化字段名）。

### 后端凭据

- **Copr**：`CoprBackend` 用 `copr.v3.Client.create_from_config_file()`（读 `~/.config/copr`）。搜索公开项目不需要有效凭据。
- **OBS**：需要 `~/.config/osc/oscrc`（api.opensuse.org 的 user/pass），无凭据则跳过并警告。`osc` 是运行时依赖（Fedora 官方源）。repo 文件下载地址：`https://download.opensuse.org/repositories/{project}/{repository}/{project}.repo`，repo ID 是文件内 section 名（冒号转下划线，如 `home:Foo` → `[home_Foo]`）。

## 安装流摘要

**默认**（Copr + OBS）：并行搜索 → 选择 → 版本回退检查 → 启用 repo → `makecache` → 解析包名 → 确认 → `dnf5 install` → 保存状态 → 询问是否禁用。

**本地 repo**（`--include-local-repo`）：搜 Fedora + RPM Fusion + Terra → 去重 → 编号列表 → 用户选 [1-N] 或 's' 继续搜 Copr/OBS → `dnf5 install`。

**移除**：搜已装包（`dnf5 repoquery --info --installed *keyword*`）→ 去重 → 列表选择 → 确认 → `dnf5 remove`（纯本地，无网络、无 repo 管理）。

## 发布与 CI

`.github/workflows/ci.yml` 是唯一 workflow，包含以下 job（矩阵展开后共 10 个）：

1. `check-versions`（pyproject.toml / copa/__init__.py / rpm/copa.spec 一致性）
2. `lint`（ruff + mypy，Python 3.11）
3. `test`（pytest，Python 3.11/3.12/3.13）
4. `build-rpm`（Fedora 44/45 容器内 `rpmbuild -bb`，noarch）
5. `build-srpm`（Fedora 45 容器内 `rpmbuild -bs`）
6. `create-release`（仅 tag 推送时）：下载 RPM/SRPM 产物 → 生成源码 tarball → 建 GitHub Release 并附产物
7. `publish-copr`（依赖 create-release，仅 tag 推送时）：用 `secrets.COPR_LOGIN`/`COPR_TOKEN` 写 `~/.config/copr` → `copr-cli build-package ruojiner/fedora-copa`

工作流内通过 `grep '__version__' copa/__init__.py` 取版本号来命名 tarball。

## 版本号：三处必须同步

发布版本号分散在三个文件，改版本时必须同时更新：

- `copa/__init__.py` 的 `__version__`（CI 以此为准生成 tarball 名）
- `rpm/copa.spec` 的 `Version:`（Makefile 从 spec 读取）
- `pyproject.toml` 的 `version`

**`make build-srpm` 的隐含先决条件**：Makefile 会 `curl` 下载 `https://github.com/.../releases/download/v{VERSION}/fedora-copa-{VERSION}.tar.gz`。本地构建 SRPM 前必须已推送同名 tag 且该 Release 存在，否则下载失败。

## 测试模式

191 个测试分布在 11 个文件。核心逻辑覆盖点：

- `DnfBackend` 测试用 `unittest.mock.patch` mock `subprocess.run`
- `AppState`/`Config` 测试用 `pytest.fixture` + `tmp_path` 建临时文件
- CLI 过滤器函数（`_filter_by_keywords` 等）直接传 Mock 对象
- `search.py` 覆盖版本回退（`_find_best_copr_chroot`）与风险分级（`_assess_copr_risk`/`_assess_obs_risk`）
- `_install_from_copr`/`_install_from_obs` 用 mock Dnf/OBS/State 覆盖安装事务流，`monkeypatch` 掉 `input`/`confirm` 跳过交互
- `CoprBackend` 用注入的 MockClient 覆盖 API 异常处理（404/403 静默、网络错误打印警告）
- `tests/test_regressions.py` 覆盖审查修复：多关键词/正则、blocked 拦截、`--copr` 直连、repo 字段、dnf5 参数与 OBS 校验
- `tests/test_fixes.py` 覆盖 0.9.15 整改：NEVRA 安装、repolist 状态列、已装包回退、Copr 配置降级、OBS 删除、audit 系统仓库等
- `tests/test_i18n.py` 覆盖 locale 优先级、翻译 key/占位符完整性、中文输入词，以及 JSON 内部枚举仍为英文
- `tests/conftest.py` 将测试 locale 固定为 `C`，保证英文断言稳定；需要中文的用例自行覆盖环境变量

## 代码风格

- **源码 UI 字符串与注释保持英文**：面向用户的文本用 `tr("English message")` 包裹，英文原文同时作为翻译 key；中文只放在 `copa/locales/zh_CN.json`（`tests/test_i18n.py` 中的中文断言除外）
- **locale 规则**：`zh_CN`（含 `zh_CN.UTF-8`）显示中文，其他 locale 显示英文；`LC_ALL` > `LC_MESSAGES` > `LANGUAGE` > `LANG`
- **内部匹配值必须保持英文**：状态/风险枚举、dnf 输出字段、Copr/OBS API state、JSON 的 `status`/`risk_level` 等只用于逻辑判断，不经过 `tr()`；只在文本展示时翻译
- `DnfBackend._run()` 强制 `LANG=C`/`LC_ALL=C` 的规定不能改动，否则中文 locale 会破坏 `repoquery` 字段解析
- `commands/*` 的 `cmd_*` 函数很长（含交互逻辑），改动时保持 ANSI 颜色码与交互流程一致
- `OBSBackend` 用同步 `httpx.Client`（懒初始化），不用 async
- 搜索支持多关键词 AND 逻辑与正则模式（`-x`）；正则模式先提取字面量作为后端查询种子，再本地过滤。过滤器函数在 `commands/search.py`
- Copr 搜索用 `copr.v3.Client.project_proxy.search()`，只对 project 名/owner 子串匹配（不含描述）
- chroot 探测：`VERSION_ID="?(\d+)"?` 正则同时处理 os-release 中带引号与不带引号的 VERSION_ID
