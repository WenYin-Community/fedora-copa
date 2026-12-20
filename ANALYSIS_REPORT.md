# fedora-copa 项目缺失与错误分析报告

生成时间：2026-12-20
分析范围：copa/ 全部源码、tests/、rpm/copa.spec、Makefile、.github/workflows/ci.yml、completions/、man/、README*.md、AGENTS.md/CLAUDE.md
验证方式：静态阅读 + 本机实测（dnf5 5.x、Fedora 45、python3.15、pytest 174 passed、ruff clean）

---

## 一、结论摘要

| 级别 | 数量 | 说明 |
|---|---|---|
| P0 严重 | 6 | 功能错误、退出码错误、可能装错包 |
| P1 重要 | 9 | 逻辑缺陷、异常处理缺口、行为与文档不符 |
| P2 中等 | 10 | 一致性、边界、UX、测试覆盖 |
| P3 轻微 | 22 | 10 项死代码 + 12 项文档/翻译/打包细节 |

关键判定：**项目整体架构清晰、测试全绿、lint 全绿，但存在若干"测试覆盖不到"的功能性缺陷**，其中 3 项会导致错误退出码或装错包，1 项（OBS 仓库文件删除）可能误删用户其他仓库文件。

---

## 二、P0 严重问题

### P0-1 `python -m copa` 永远返回退出码 0

- 位置：`copa/__main__.py:6`
- 现象：`main()` 的返回值被丢弃，未传给 `sys.exit()`。
- 实测：`python3 -m copa remove __nope__` → exit=0；而 `main(['remove','__nope__'])` → 1。控制台脚本 `copa` 走 `copa.cli:main` 正常（exit=1）。
- 影响：CI / 脚本用 `python -m copa` 判断成败会全部误判为成功。
- 修复：`sys.exit(main())`

### P0-2 本地仓库安装不锁定 repo，可能装到别的源

- 位置：`copa/commands/install.py:157`、`:194`（`dnf.install(target_name)`）
- 现象：`DnfBackend.install()` 支持 `repo` 参数，但该参数会限制整个依赖解析范围，不能作为选择来源的方案；本地仓库安装路径当前既不传 `repo`，也没有用 NEVRA 锁定选中的具体构建，dnf 会按 EVR 从**所有已启用仓库**中选最新版。
- 影响：用户在列表里选了 Fedora 的包，实际可能被 Copr/OBS/第三方源的同名高版本覆盖；`--official-only` 的语义也被破坏。
- 修复：用完整 NEVRA（`name-[epoch:]version-release.arch`，可由 `Package.evr`/`Package.arch` 构造）锁定用户选中的包；不要改用 `dnf.install(..., repo=...)`——dnf5 的 `--repo` 语义是“仅启用指定仓库”，会限制依赖解析范围，可能导致 Copr/RPM Fusion 包因依赖只存在于 Fedora 官方源而安装失败。

### P0-3 Copr/OBS 安装同样不锁定 repo

- 位置：`copa/commands/install.py:581`、`:741`
- 现象：`_resolve_package_name()` 在指定 repo 内解析出包名后，`dnf.install(install_name)` 仍只按包名安装，未用 NEVRA 锁定选中的构建。`_install_from_copr` 算出的 `repo_id`（:495）实际还传给了 `_resolve_package_name()`（:555-557）用于搜索包名，并非只用于 state 记录；问题在于最终安装没有锁定选中的包来源。
- 影响：启用 Copr 后安装，若其他已启用仓库有同名更高版本，copa 会装成其他仓库的包，而 state 却记录为"从 Copr 安装"，`copa list` / `audit` 后续判断全部失真。
- 修复：用所选包的完整 NEVRA（`name-[epoch:]version-release.arch`）调用 `dnf.install()`；这需要 `_resolve_package_name()` 返回所选 `Package` 或同时返回 NEVRA。不要用 `repo=repo_id`，原因同 P0-2。

### P0-4 `repolist --all` 解析错误：`Repo.enabled` 恒为 True，`name` 混入 status 列

- 位置：`copa/dnf_backend.py:151-169`（`_parse_repolist`）
- 现象：dnf5/dnf 的 `repolist --all` 输出是三列 `repo id / repo name / status`，解析按 `split(None, 1)` 只切两段，`status` 被并进 `name`，且 `enabled` 硬编码 `True`。
- 实测：`repolist(enabled_only=False)` 返回 50 条，其中 32 条 `name` 末尾带 "disabled"，全部 `enabled=True`。
- 影响：`copa repo list` 靠"再调一次 `repolist --enabled` 求交集"（`commands/repo.py:26-27`）侥幸正确，但 `Repo.enabled` 字段本身是错的；`_repo_list` 多跑一次 dnf。任何未来依赖 `Repo.enabled` 的代码都会出错。
- 修复：按列宽或按 status 列解析，`--all` 时设置真实 `enabled`。

### P0-5 OBS 仓库文件删除可能误删其他项目的 repo 文件

- 位置：`copa/obs_backend.py:366-386`（`remove_repo_file`）
- 现象：项目名含 `_` 时，额外把**所有**下划线替换成冒号生成"备选路径"，并 `sudo rm -f` 两个路径。
- 实测推导：`home:user:my_project` → 同时删除 `home:user:my_project.repo` 和 `home:user:my:project.repo`；后者是完全不同的 OBS 项目。
- 影响：`copa repo remove obs:home:user:my_project` 可能静默删掉用户另一个 OBS 仓库的配置文件。
- 修复：只删 `project.repo`；或仅在 `project` 本身就是下划线形式时才尝试冒号形式，且只替换第一个 `_`。

### P0-6 `copa repoquery` / `info` 对"已装但源里没有"的包报"不存在"

- 位置：`copa/dnf_backend.py:296-312`（`query_requires/query_provides/query_files/query_info`）、`commands/info.py:97`
- 现象：这些方法不加 `--available`/`--installed`，dnf5 `repoquery` 默认只查 `--available`。
- 实测：`copa repoquery cc-switch --requires` → "未找到软件包"；`dnf5 repoquery --installed --requires cc-switch` → 正常返回 8 条依赖（含 `rpmlib(...)` 条目）。
- 影响：本机已装但源中已下架的包（extras）无法查询依赖/文件/信息。
- 修复：先查 `--available`，为空再查 `--installed`（`search_providers` 已是这个模式，可复用）。

---

## 三、P1 重要问题

### P1-1 `cmd_search` 在 `--json` 模式下吞掉所有错误

- 位置：`copa/commands/search.py:163-166`、`:174-180`、`:188-193`
- 现象：`--obs-only + --no-obs` 冲突、非法正则两种错误，在 `use_json` 时只 `return 1` 不输出任何内容；正则无字面量种子这一条已在 `search.py:190` 输出 `{"error": ...}`，不属于静默分支。
- 实测：`copa search -x '[' --json` → 无输出；`copa search --obs-only --no-obs --json foo` → 无输出；`copa search -x '.*' --json` → 输出 JSON 错误。
- 对比：`list`/`info`/`repoquery`/`provides` 的 JSON 错误路径都会输出 `{"error": ...}`。
- 修复：为前两条静默分支统一输出 `{"error": ...}` JSON。

### P1-2 `cmd_search` 无结果时静默返回 0

- 位置：`copa/commands/search.py` 结尾 `return 0`
- 实测：`copa search --official-only zzzznotexistpkg` → 只打印"正在搜索：..."，无"未找到"提示，exit=0。
- 影响：脚本无法区分"搜到了"和"没搜到"；交互用户也得不到明确反馈。
- 修复：无任何结果时打印提示并返回 1。

### P1-3 `CoprBackend()` 构造异常未捕获，配置损坏时直接抛 traceback

- 位置：`copa/copr_backend.py:58`（`Client.create_from_config_file()`）；调用点 `commands/search.py:197`、`install.py:80`、`list.py:15`、`info.py:17`、`admin.py:178`
- 现象：`~/.config/copr` 存在但 `copr_url` 为 http 时，python-copr 抛 `CoprConfigException`。
- 实测（临时 HOME 模拟）：`copa list` 直接抛 `CoprConfigException`（完整 Python traceback，rc=1）。
- 影响：`copa list`（不需要联网）也会因配置问题崩溃；用户体验差。
- 修复：构造处捕获 `CoprConfigException`，给出可读提示；`list`/`audit` 等不需要 Copr API 的路径延迟构造。另注意 `cmd_search`/`cmd_install` 在 `--official-only`/`--obs-only` 等不使用 Copr 的路径也始终构造 `CoprBackend()`（`search.py:197`、`install.py:80`），同样会无谓崩溃。

### P1-4 `CoprBackend.search_projects` 对非 Copr 异常直接 `raise`

- 位置：`copa/copr_backend.py:93`
- 现象：线程内捕获的异常若不是 `CoprException` 子类，在主线程重新抛出。
- 影响：python-copr 会将常见 `ConnectionError` 包装为 `CoprRequestException`（属于 `CoprException`），但 `ReadTimeout` 等其他 `RequestException`/非预期异常仍可能直接逃逸；此时 `cmd_search`（顺序调用）会整体崩溃，而 `cmd_install`（`ThreadPoolExecutor` + `except Exception`）会静默吞掉——同一故障两种表现。实际触发面比“所有网络异常”窄。
- 修复：统一为"打印警告 + 返回空"。

### P1-5 `makecache()` 返回值被忽略

- 位置：`commands/install.py:547`、`:707`、`commands/repo.py:284`
- 现象：`dnf.makecache()` 返回 bool，三处均不检查。
- 影响：缓存刷新失败后继续走 `_resolve_package_name`，最终报"仓库里没有这个包"，误导用户去 disable/remove 仓库。
- 修复：失败时中止并明确提示。

### P1-6 `repo enable` 记录了并未使用的 chroot

- 位置：`copa/commands/repo.py:190`，同样的问题也存在于 `copa/commands/install.py:598`
- 现象：`chroot = requested_chroot or dnf.get_chroot()` 写入 state，但实际 `dnf.copr_enable(repo_name, requested_chroot)` 传的是 `None`（让 dnf 生成 `$releasever` 仓库）；安装路径 `_install_from_copr` 同样把 `use_chroot` 写入 state，而启用时可能传 `None`（`install.py:541-542`）。
- 影响：state 里 `chroot` 字段与真实 repo 配置不符，`copa repo list` 对仅存在于 state 的仓库展示会误导。目前没有后续逻辑依赖该字段做判断，但记录值本身不准确。
- 修复：未指定 chroot 且实际动态启用时，state 中存空串或 `"$releasever-$basearch"`；安装路径同步修正。

### P1-7 `_install_from_obs` 在无可用仓库时返回 0（成功）

- 位置：`copa/commands/install.py:689-690`
- 现象：`if not selected.best_repo: return 0`，但 `search_obs` 已过滤掉 `repos` 为空的包，正常不会走到；一旦走到（例如 `--copr` 路径误用）会静默"成功"。
- 修复：返回 1。

### P1-8 OBS 版本回退确认不认 `--assumeyes`

- 位置：`copa/commands/install.py:685`（`if not args.allow_obs_fallback`）
- 现象：Copr 路径（`:528`）用 `if not args.assumeyes` 跳过确认，OBS 路径只看 `--allow-obs-fallback`。
- 影响：`copa install pkg -y` 走 OBS 且版本回退时仍会交互确认；非交互（管道）下 `confirm()` 走 EOF 默认 `False` → 静默取消并返回 0。
- 修复：`if not (args.assumeyes or args.allow_obs_fallback)`。

### P1-9 `--json` 支持不一致，且补全脚本撒谎

- 位置：`copa/cli.py`（`install`/`remove`/`repo enable|disable|remove` 无 `--json`）、`completions/copa.bash:20`、`completions/_copa:56`
- 实测：`copa install foo --json` → `error: unrecognized arguments: --json`；`copa repo enable copr:a/b --json` → 同样报错。
- 但 bash/zsh 补全都给 `install` 列了 `--json`，README:350 也把 `--json` 列为全局选项。
- 另：`copa --json install x` 被接受但 `cmd_install` 完全忽略 `args.json`，仍输出人类文本。
- 修复：要么给这些子命令加 `--json` 并实现，要么从补全/README 移除。

---

## 四、P2 中等问题

### P2-1 仓库分类启发式会误判第三方源为 Fedora 官方

- 位置：`copa/dnf_backend.py:186-205`
- 现象：`"fedora" in id or "updates" in id` 归入 `fedora` 分类。
- 实测：`myrepo-updates`、`docker-ce-updates` 被分类为 `fedora`。
- 影响：`--official-only` 会搜到第三方源，`copa search` 结果标签显示为 "Fedora"，误导用户以为是官方包（安全语义问题）。
- 修复：用白名单（`fedora`、`updates`、`updates-testing`、`fedora-cisco-openh264` 等）或 `repolist` 的 repo name 校验。

### P2-2 OBS 分类只认 `home_`/`home:` 前缀

- 位置：`copa/dnf_backend.py:199-200`
- 实测：真实 OBS 项目 `devel:languages:python`（repo id `devel_languages_python`）被归入 `other`。
- 影响：`get_enabled_repos()` 的 `obs` 分类不完整，且该分类目前没有被任何命令使用；`copa repo list` 另走 `OBSBackend.installed_repo_ids()`（`commands/repo.py:34-41`）扫描 repo 文件，不受此分类影响。
- 修复：若将来需要使用 `get_enabled_repos()["obs"]`，应统一用 `OBSBackend.installed_repo_ids()` 判定；否则可删除该分类。

### P2-3 `cmd_search` 先搜索后打印"Searching {source}..."

- 位置：`copa/commands/search.py:236-245`
- 现象：`_search_local_repos()` 已经全部搜完，之后才在循环里打印 `Searching Fedora...`，且只在有结果时才打印。
- 影响：慢搜索时无进度反馈；无结果时连"搜索过"都不显示。
- 修复：搜索前打印（`_search_local_repos` 已有 `verbose` 参数，`cmd_search` 没传）。

### P2-4 `copa audit` 只审计 state 里记录的仓库

- 位置：`copa/commands/admin.py:212`、`:308`
- 现象：只遍历 `state.copr_repos` / `state.obs_repos`，不查系统实际启用的第三方源。
- 影响：帮助文本写"审计已启用的 Copr 仓库"（`cli.py:266`），实际只审计 copa 自己启用过的；用户用 `dnf copr enable` 手动启用的仓库完全不被检查——这正是 audit 最有价值的场景。
- 修复：合并 `dnf.repolist()` 的 copr/obs 分类与 state。

### P2-5 `copa info` 不查 OBS

- 位置：`copa/commands/info.py`（全文无 OBS 引用）
- 现象：`info` 只查本地 repo + Copr。
- 影响：`copa info` 与 `copa search` 覆盖范围不一致。
- 修复：补 OBS 查询或明确文档说明。

### P2-6 `cmd_list` 无条件构造 `CoprBackend()`

- 位置：`copa/commands/list.py:15`
- 现象：即使不带 `--packages`（只列 state）也会构造 Copr 客户端。
- 影响：Copr 配置损坏时 `copa list` 崩溃（本可纯本地完成）。
- 修复：延迟到 `args.packages` 分支内构造；`cmd_search`/`cmd_install` 在不需要 Copr 的路径也应同样延迟（见 P1-3）。

### P2-7 `cmd_remove` 不更新 state

- 位置：`copa/commands/admin.py`（`cmd_remove` 全文无 `AppState`）
- 现象：`copa remove pkg` 后，state 里对应 repo 的 `installed_packages` 仍保留该包。
- 影响：`copa list` / `audit` 显示已卸载的包；后续 `repo remove` 提示不准确。
- 修复：卸载成功后从 state 移除包名。

### P2-8 `copa doctor` 翻译键缺失

- 实测：`zh_CN.json` 缺 `dnf5`、`dnf`、`copr-cli`、`python-copr`、`Copr API`、`OBS API`、`rpm-ostree`（`admin.py:141-143` 用 `tr(check['name'])` / `tr(check['detail'])` 动态翻译）。
- 影响：中文环境下 doctor 输出中英混杂。
- 注意：这些 key 走的是动态 `tr()`，现有 `tests/test_i18n.py` 的"字面量覆盖"检查查不出来。
- 修复：补翻译 + 给 i18n 测试加动态 key 断言。

### P2-9 补全脚本与实际 CLI 不符

- `completions/copa.bash:7`、`completions/_copa:6-16`：命令列表**缺 `remove`**。
- `completions/copa.bash:16`、`_copa:32-40`：search 缺 `-x/--regex`。
- `completions/copa.bash:10`：全局 `--json` 提示存在但部分子命令不支持（见 P1-9）。
- `completions/copa.bash:39-46`：`copr|obs)` 分支判断 `COMP_WORDS[COMP_CWORD-2]`，逻辑可疑（`copa repo enable copr:...` 场景）。
- `completions/_copa:62`：`repo` 补全写死 `'2:repo:'`，`repo enable` 的可选 chroot 未体现。

### P2-10 测试覆盖缺口（174 个测试，但核心命令几乎裸奔）

- 实测统计各 `cmd_*` 在 `tests/*.py` 中的引用次数：

| 命令 | 引用次数 |
|---|---|
| `cmd_search` | 6 |
| `cmd_remove` | 6 |
| `cmd_repo` / `_repo_list` | 4 / 2 |
| `cmd_audit` | 1（仅 i18n 测试） |
| `cmd_install` | **0** |
| `cmd_info` | **0** |
| `cmd_list` | **0** |
| `cmd_repoquery` | **0** |
| `cmd_provides` | **0** |
| `cmd_doctor` | **0** |

- 说明：`tests/test_install.py` 测的是 `_install_from_copr`/`_install_from_obs`，不是 `cmd_install` 主流程（搜索/并行/选择/本地仓库分支全未覆盖）。
- 覆盖缺口直接对应上面 P0-2/P0-3/P0-6/P1-5/P1-7/P1-8 未被发现。

---

## 五、P3 轻微问题

### 死代码 / 未使用定义

以下按“生产代码调用”口径统计；部分符号仍被 tests 覆盖，不能据此直接删除。

| 位置 | 内容 | 说明 |
|---|---|---|
| `copa/config.py:11` | `DEFAULT_CONFIG` | 定义后从未被引用（`Config.load` 用 dataclass 默认值） |
| `copa/search.py:14` | `BLOCK_WORDS` | 未使用；风险词在 `_assess_copr_risk` 里硬编码字面量，`cmd_audit` 又自己拼一遍 → 三处重复 |
| `copa/copr_backend.py:188` | `check_package_exists` | 无生产调用点（`tests/test_copr_backend.py:110-119` 有覆盖） |
| `copa/copr_backend.py:41` | `CoprPackage.source_name` | 生产代码从未读取（`tests/test_copr_backend.py:130` 有断言），且注释自称"Usually the source package name"但实际赋的是 `pkg.name`（误导） |
| `copa/dnf_backend.py:276` | `copr_list` | 无调用点 |
| `copa/obs_backend.py:149` | `search_projects` | 无调用点（`search.py` 只用 `search_packages` / `search_packages_by_project`） |
| `copa/obs_backend.py:74` | `OBSRepo.repo_url` | 字段从未被读取（下载走 `get_repo_file_url`） |
| `copa/state.py:148`、`:205` | `was_enabled_by_copa` / `was_obs_enabled_by_copa` | 无生产调用点（`was_enabled_by_copa` 在 `tests/test_state.py:118,130` 有覆盖） |
| `copa/ui.py:5` | `GREEN` | 仅在 `cli.py:37` 的 `__all__` 里被 re-export，无实际使用 |
| `copa/config.py` | `Config.save` / `generate_example` | 仅测试使用，CLI 无 `config` 子命令，用户无法从 CLI 生成配置 |

### 文档 / 打包 / 翻译细节

1. **`rpm/copa.spec` 未打包 LICENSE**：`%files` 只有 `%doc README.md README_zh.md`，缺 `%license LICENSE`（GPL-2.0-or-later 项目应带许可证）。
2. **`rpm/build.sh` 完全过期**：硬编码 `PACKAGE="copa"`、`VERSION="0.1.0"`、Fedora 43/44、`--define "fedora 43"`，与 `Makefile`（44/45）和 spec（0.9.12）矛盾，且已被 git 跟踪。
3. **`Makefile build-fedora44` / `build-fedora45` 完全相同**：都是 `rpmbuild -bb --target noarch`，无任何 Fedora 版本差异；`make build` 会把同一 noarch RPM 构建两次。
4. **CI 重复代码**：`ci.yml` 中"创建源码 tarball"的 shell 块在 `build-rpm`、`build-srpm`、`create-release` 三处逐字重复。
5. **CI `check-versions` 用 `grep '^version' pyproject.toml | head -1`**：`pyproject.toml` 中 `[tool.mypy] python_version` 不匹配 `^version`，当前侥幸正确，但脆弱。
6. **`AGENTS.md` / `CLAUDE.md` 内容重复**：仅首行标题与第 2 行工具名不同，两份需同步维护。
7. **`docs/copa-plan.md`（1422 行）与 `docs/api-notes.md`（284 行）已过期**：后者整篇讲 libdnf5 Python 绑定，而项目明确"不依赖 libdnf5 Python 绑定"。
8. **`copa/py.typed` 缺失**：`pyproject.toml` 配了 mypy 但未标记 PEP 561，下游拿不到类型信息。
9. **翻译目录有 23 个 key 无对应字面量 `tr()`**：其中风险等级/状态枚举（`low`/`medium`/`high`/`blocked`/`enabled`/`disabled`/`system`/`copa`）、audit 的 issue 模板、`'Atomic system detected, not supported yet'`（`admin.py:127` 作为 detail，`admin.py:141` 调 `tr(check['detail'])`）以及 `'Regex search needs at least two literal characters...'`（`search.py:188` 调 `tr(message_en)`）都属于动态 `tr()` 使用，并非死 key。真正没有翻译路径的约 5 个：`'Copr project not found: {project}'`、`'Invalid format, expected OWNER/PROJECT'`、`'No packages found or project does not exist'`、`'Package {package} not found'`、`'Package {package} not found or error querying'`；其中部分字符串用于 JSON 错误输出，按设计应保持英文，但对应翻译 key 可以删除。
10. **`search_providers` 文档与实现不符**：docstring 说"先查已装，未命中再查可用源"，实现确实如此（正确）；但 `query_*` 系列方法没有这层回退（见 P0-6），两套方法行为不一致。
11. **`cmd_doctor` 把 `Copr API` 网络可达性设为 `required=True`**：离线环境 `copa doctor` 返回 1，可能过于严格（`copa remove`/`repoquery` 等纯本地命令离线可用）。
12. **`copa/utils.py` 的 `YES_ANSWERS`/`NO_ANSWERS` 等用 `\uXXXX` 转义**：注释解释是"保持源文件纯 ASCII"，但 `copa/locales/zh_CN.json` 与多处 `tr()` 已是 UTF-8，转义反而降低可读性。

---

## 六、已验证正常的部分（避免误判）

- 版本号三处一致：`pyproject.toml` / `copa/__init__.py` / `rpm/copa.spec` 均为 `0.9.12`。
- `pytest tests/` → **174 passed**；`ruff check .` → **All checks passed**。
- `mypy` 本机 `~/.local/bin/mypy` 存在，但运行时报 `ModuleNotFoundError: No module named 'mypy'`，属于安装损坏，**未能验证**（CI 里会跑）。
- `dnf5`/`dnf` 兼容：`--repo` vs `--repoid`、`repoquery --file`、`makecache --refresh`、`config-manager setopt` 均实测可用。
- `_glob_escape` 转义正确（`*`→`[*]`、`[`→`[[]`、`]`→`[]]`、`?`→`[?]`），dnf5 glob 本身不区分大小写。
- `search_in_repos` 传多个 `--repo` 实测有效。
- OBS repo 文件 URL 格式（`{project}.repo`，section 名冒号转下划线）为报告作者实测结论，本轮未重复调用外部服务复核。
- `tr()` 翻译目录：240 个字面量 `tr()` **全部**在 `zh_CN.json` 中有对应 key；占位符一致性 0 处不匹配；无非法占位符。
- `spec` changelog 12 条日期的星期全部正确。
- Copr 搜索大小写不敏感（`ghostty`/`GHOSTTY`/`Ghostty` 均返回结果）为报告作者实测结论，本轮未重复调用外部 API 复核；`search.py` 先 lowercase 再查无问题。
- `--json` 在 `search`/`info`/`list`/`repoquery`/`provides`/`doctor`/`audit`/`repo list` 子命令后置位置均可用。
- 状态文件原子写（`tempfile` + `os.replace`）、配置分节容错、state 逐条容错均已实现。

---

## 七、建议修复优先级

**第一批（必须修，影响正确性）**
1. P0-1 `__main__.py` 退出码
2. P0-2 / P0-3 用完整 NEVRA 锁定用户选中的包
3. P0-5 OBS repo 文件误删
4. P0-4 `repolist --all` 解析
5. P0-6 `query_*` 加 `--installed` 回退

**第二批（重要缺陷）**
6. P1-1 / P1-2 `cmd_search` JSON 错误输出 + 无结果返回码
7. P1-3 / P1-4 Copr 异常统一处理
8. P1-5 `makecache` 返回值检查
9. P1-8 OBS 回退确认认 `--assumeyes`
10. P1-9 `--json` 支持对齐（补全 + README + 实现）

**第三批（一致性 / 覆盖）**
11. P2-1 / P2-2 仓库分类改为白名单 + `installed_repo_ids`
12. P2-4 `audit` 覆盖系统实际启用的第三方源
13. P2-7 `remove` 同步 state
14. P2-10 为 `cmd_install`/`cmd_info`/`cmd_list`/`cmd_repoquery`/`cmd_provides`/`cmd_doctor` 补测试
15. P2-8 / P2-9 翻译与补全脚本修正

**第四批（清理）**
16. P3 死代码删除、`rpm/build.sh` 删除、`LICENSE` 打包、`Makefile` 去重、CI 去重、过期文档处理

---

## 八、风险提示

- P0-2 / P0-3 属于"静默装错包"，不会报错，只在用户后续发现版本/来源不对时才暴露，**建议优先修**。
- P0-5 涉及 `sudo rm`，误删后需用户手动恢复仓库配置。
- P1-3 / P1-4 的异常处理缺口在网络异常或配置损坏时才会触发，日常使用不易发现。
- 本报告未验证 `mypy`（本机 `mypy` 可执行文件存在但模块导入失败）与 Copr 真实 API 的 `project_proxy.search` 分页行为。

---

## 九、整改状态（v0.9.15）

以下问题已在 v0.9.15 修复并补充回归测试：

- P0-1 退出码、P0-2/P0-3 NEVRA 安装、P0-4 repolist 解析、P0-5 OBS 删除、P0-6 已装包查询回退。
- P1-1/P1-2 搜索错误与无结果返回码、P1-3/P1-4 Copr 异常处理、P1-5 makecache 检查、P1-6 chroot 状态、P1-7 OBS 空仓库返回码、P1-8 OBS `-y` 回退、P1-9 JSON 支持范围。
- P2-1/P2-2 仓库分类、P2-3 搜索进度、P2-4 audit 系统仓库、P2-5 OBS info、P2-6 list 延迟构造、P2-7 remove 同步 state、P2-8 doctor 翻译、P2-9 补全、P2-10 命令测试。
- P3 文档/打包/CI/翻译/死代码清理项已处理；`check_package_exists`、`CoprPackage.source_name`、`OBSBackend.search_projects`、`OBSRepo.repo_url`、`AppState.was_*`、`Config.save/generate_example` 因仍有测试或公共辅助用途而保留。

验证：191 个测试通过，ruff 通过，本地 0.9.15 noarch RPM 构建通过。
