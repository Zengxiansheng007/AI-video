# GitHub 工单约定

本项目使用 [Zengxiansheng007/AI-video](https://github.com/Zengxiansheng007/AI-video/issues) 的 GitHub Issues 管理规格和工单。

## 仓库选择与认证

- 配置工单或发布一批规格和工单前，从本机 setup-matt-pocock-skills 的仓库登记表列出可选仓库，向用户确认本次目标。用户已在本次请求中明确指定仓库时直接沿用。项目配置、origin 和上次选择只作推荐。
- 使用已认证的 Codex GitHub 连接器。本机 Git 使用 Git Credential Manager。只记录凭据来源，禁止在仓库、远程地址或工单里保存凭据。
- 显式传入已确认的完整仓库名。目标是本项目时，连接器使用 `Zengxiansheng007/AI-video`，已登录的 GitHub CLI 使用 `--repo Zengxiansheng007/AI-video`。
- 公开读取不代表具有写权限。发布前核对身份、目标和授权范围，避免提交本地路径、账号数据及原始素材。

## 工单操作

1. 按标题、状态与标签查重，处理已有工单前先读正文、评论与依赖。
2. 规格使用父工单，可独立验收的任务使用子工单。优先使用 GitHub 原生子工单与阻塞关系。不可用时，在父工单维护清单，子工单注明 `Part of #编号` 和 `Blocked by: #编号`。
3. 所有阻塞项已关闭且无人认领时才可领取。领取后记录负责人。调整标签时保留无关标签。
4. 完成后附上结果和验收依据，再按授权关闭。回读状态与链接，避免重复创建或重复评论。

Wayfinder 使用 `wayfinder:map` 标记决策地图，子项按类型使用 `wayfinder:research`、`wayfinder:prototype`、`wayfinder:grilling` 或 `wayfinder:task`。按地图顺序选择开放且无阻塞的子项，解决后回写结论链接。

**PRs as a request surface: no.**
