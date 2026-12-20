# API 调研笔记

本文件记录 `copa` 当前实际使用的后端接口。项目**不使用** libdnf5 的 Python 绑定，而是通过 `dnf5`/`dnf` CLI 子进程交互，以兼容不同 Fedora 版本。

## DNF5 / DNF CLI

### 选择命令

`copa.utils.get_dnf_binary()` 优先返回 `dnf5`，不可用时回退到 `dnf`。后端通过 `DnfBackend._repo_flag` 适配两者：

- dnf5：`--repo`
- dnf：`--repoid`

### 常用查询

```bash
dnf5 repoquery --info '*keyword*'
dnf5 repoquery --info --installed '*keyword*'
dnf5 repoquery --requires PACKAGE
dnf5 repoquery --provides PACKAGE
dnf5 repoquery --list PACKAGE
dnf5 repoquery --file /usr/bin/vim
```

dnf5 的 `repoquery` 默认查询可用包（等价 `--available`）。`DnfBackend._query_lines()` 和 `query_info()` 在可用包查询为空时会回退到 `--installed`，以支持已安装但源中已下架的包。

### 输出字段

`repoquery --info` 的字段解析兼容：

- `Repository`
- `From repository`
- `Repo`

`DnfBackend._run()` 强制设置 `LANG=C`/`LC_ALL=C`，避免本地化字段名破坏解析。

### 仓库管理

```bash
dnf5 copr enable OWNER/PROJECT [CHROOT]
dnf5 copr disable OWNER/PROJECT
dnf5 copr remove OWNER/PROJECT
dnf5 makecache --refresh
dnf5 config-manager setopt REPO_ID.enabled=0
```

`dnf5 copr enable` 不传 `CHROOT` 时会生成 `fedora-$releasever-$basearch` 的动态 repo；传入 chroot 则会固定 Fedora 版本。`copa` 仅在用户显式指定 `--chroot` 或 Copr 版本回退时传入 chroot。

### repo list 输出

`dnf5 repolist --all` 为三列：

```text
repo id    repo name    status
```

状态列可能是 `enabled` 或 `disabled`。仓库名可能包含空格，解析时不能简单 `split(None, 1)`。

## Copr API

使用 `python-copr`（`copr.v3`）：

```python
from copr.v3 import Client
client = Client.create_from_config_file()
client.project_proxy.search("ghostty")
client.project_proxy.get("owner", "project")
client.package_proxy.get_list("owner", "project")
client.build_proxy.get_list("owner", "project", pagination={"limit": 10})
```

公开项目搜索不需要有效凭据；配置损坏（例如 `copr_url` 使用 http）时 `CoprConfigException` 会被 `CoprBackend` 捕获并降级为空结果。

## openSUSE OBS API

OBS 使用 XML API：

```text
GET https://api.opensuse.org/search/package?match=contains(@name,'keyword')
GET https://api.opensuse.org/search/project?match=contains(@name,'keyword')
GET https://api.opensuse.org/source/{project}/_meta
```

凭据从 `~/.config/osc/oscrc` 读取；没有凭据时跳过 OBS 搜索。

OBS 仓库文件下载地址：

```text
https://download.opensuse.org/repositories/{project}/{repository}/{project}.repo
```

repo 文件 section 名通常是项目名中的冒号替换为下划线，例如 `home:Foo` → `[home_Foo]`。
