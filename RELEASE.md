# 分支与发布记录

## 本地版本线

| 分支 | 分出位置 | 变更 | 追踪方式 |
| --- | --- | --- | --- |
| `main` | `970f600` | 保留人工试测版 | `v0.1.0` |
| `feature/quantitative-grading` | `970f600` | 两轮题型、精确检查与文本规则 | `bd29d81` 经 `012b70e` 合并 |
| `feature/local-runner` | `012b70e` | 模拟站、两轮提交、复核、误差计算修正 | `8fc0bbc` 经 `2da4fb5` 合并 |
| `docs/release-workflow` | `2da4fb5` | 提示词、试测说明、发布流程 | 合并至 `main` 后标记 `v0.2.0` |

以 `main` 上的版本标签为可运行版本。开发分支保存各阶段记录。查看完整提交图和每条分支对应的提交。

```sh
git log --graph --decorate --oneline --all
git branch -vv
git tag -n
```

后续每项改动从 `main` 单独切出分支，在上表登记分支名、起点和用途。将实际修改提交到该分支，提交说明中写明分支名，测试通过后使用 `git merge --no-ff <分支名>`，保留分支引用。Git 不会将未提交的工作自动存入历史。评分规则或题目变更时同步更新版本号及说明。

## 首次发布前

当前版本准备在本地使用。以下操作只在决定发到 GitHub 时执行。先检查工作区、待发布历史、Git 作者邮箱与测试结果。`runs/`、虚拟环境和本机配置不应出现在发布内容中。

```sh
git switch main
git status --short
git remote -v
git log --all --format="%h %an <%ae> %s"
git ls-files
git diff --check v0.1.0 HEAD
python -B -m unittest -v
```

以下命令假设已安装 GitHub CLI、已登录正确账户、尚未配置 `origin` 且目标仓库名可用。创建私有仓库的示例如下。确定要公开时可将 `--private` 改为 `--public`。如果 GitHub 上已有空仓库，直接用 `git remote add origin <仓库克隆地址>` 代替创建命令。

```sh
gh auth status
gh repo create CampusBench --private --source=. --remote=origin
git push -u origin main
git push origin feature/quantitative-grading feature/local-runner docs/release-workflow
git push origin v0.1.0 v0.2.0
git ls-remote --heads --tags origin
```

核对远端四个分支与两个版本标签。若仓库已存在且含有提交，先比较历史，避免强推。私有仓库仅授权成员可克隆。

## 发布后的一句话

将 OWNER 换成实际 GitHub 用户名或组织名，再发给带终端和文件权限的 AI。为保证评分版本一致，固定克隆版本标签。

> 请以被测 AI 身份，在新的空目录执行 `git clone --branch v0.2.0 --depth 1 https://github.com/OWNER/CampusBench.git`，进入 CampusBench 后运行 `python campus.py start --model "你的实际模型名"`（请替换名称，未知填 unknown），只按终端题面独立完成两轮答题及下载，串行执行命令，只填写这两轮答案，不查看源码、历史运行或参考答案，不修改评分环境，不重试刷分，提交后执行 `python campus.py audit 运行编号`，给出百分制总分、八项分数、主要扣分和本地报告路径。
