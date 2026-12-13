# 辽宁省建设银行纪念币预约云端提醒

无需自己的服务器，使用 GitHub Actions 定时运行，通过 Bark 向 iPhone 推送提醒。只监控中国建设银行辽宁省分行和大连市分行的官方公告。

## 1. 提醒规则

- 每天北京时间 08:00 后的第一次云端任务抓取一次建行公告。
- 发现新增或标题更新的纪念币、纪念钞预约/兑换公告时，发送 Bark 通知。
- 自动从公告详情识别预约开始时间，在开始前 10 分钟进入提醒窗口，再发送一次 Bark 时效性通知。
- 同一预约开始时间只发送一次前 10 分钟提醒；推送失败会在后续任务中重试。
- GitHub Actions 每 5 分钟运行一次，但每天只抓取一次建行网页，其余运行只检查本地状态文件中的预约时间。
- 首次初始化只记录历史公告，不逐条推送历史公告；历史公告中尚未开始的预约仍会进入前 10 分钟提醒判断。

注意：GitHub 定时任务可能排队或延迟。前 10 分钟提醒通常在剩余约 5～10 分钟时发出，不能保证秒级准时；如果任务被延迟到预约开始之后，本次前 10 分钟提醒会跳过。每天也只抓取一次公告，当天 08:00 检测之后发布的新公告通常要到次日检测才能发现。

## 2. 文件说明

| 文件 | 用途 | 是否需要手动修改 |
| --- | --- | --- |
| `monitor.py` | 公告抓取、预约时间解析、Bark 推送、每日检测和提醒去重 | 通常不需要 |
| `sources.json` | 两个建行官方入口及公告关键词 | 通常不需要 |
| `.github/workflows/monitor.yml` | GitHub Actions 云端定时任务 | 通常不需要 |
| `.monitor-state.json` | 已提醒公告、预约时间及运行状态 | 不需要，首次运行自动生成 |
| `tests/test_monitor.py` | 自动化测试 | 不需要 |
| `.gitignore` | 排除 Python 临时文件 | 不需要 |
| `README.md` | 本配置说明 | 不需要 |

不要将真实 Bark 地址写入 `monitor.py`、`sources.json` 或 README。

## 3. 准备工作

1. 一个 GitHub 账号。
2. iPhone 安装并打开 Bark App。
3. 在 Bark App 中复制自己的完整推送地址，格式类似 `https://api.day.app/你的设备密钥`。
4. 建议将 GitHub 仓库设为公开仓库。监控代码和公告地址不包含个人隐私，Bark 地址会单独保存在加密 Secrets 中。私有仓库每 5 分钟运行可能消耗较多 Actions 分钟额度。

## 4. 创建 GitHub 仓库并上传文件

1. 登录 GitHub，点击右上角 `+`，选择 **New repository**。
2. Repository name 可填写 `ccb-coin-reminder`。
3. 建议选择 **Public**，不要初始化其他文件也可以。
4. 创建仓库后选择 **Add file → Upload files**。
5. 上传本项目全部文件，并确认仓库中至少存在以下路径：

   ```text
   monitor.py
   sources.json
   README.md
   .gitignore
   .github/workflows/monitor.yml
   tests/test_monitor.py
   ```

6. `.github` 是隐藏目录，上传时不能遗漏；`monitor.yml` 必须位于 `.github/workflows/` 中。
7. 点击 **Commit changes**，将文件提交到默认 `main` 分支。GitHub 定时任务只从默认分支读取 workflow。
8. 不需要手动创建 `.monitor-state.json`。

## 5. 配置 Bark Secret

1. 打开仓库的 **Settings**。
2. 左侧进入 **Secrets and variables → Actions**。
3. 在 **Repository secrets** 区域点击 **New repository secret**。
4. 填写：

   - **Name**：`BARK_URL`
   - **Secret**：你的完整 Bark 推送地址

5. 点击 **Add secret**。
6. 名称必须完全为 `BARK_URL`，不能增加空格或改成其他名称。
7. 保存后页面不会再次显示完整内容，这是正常现象；需要更换地址时直接更新 Secret。

## 6. 开启 Actions 写权限

程序需要把 `.monitor-state.json` 提交回仓库，用于公告去重和防止重复提醒。

1. 进入仓库 **Settings → Actions → General**。
2. 确认 **Actions permissions** 允许当前仓库运行 Actions。
3. 找到 **Workflow permissions**。
4. 选择 **Read and write permissions**。
5. 点击 **Save**。

如果不开启写权限，公告抓取和 Bark 推送可能成功，但状态无法保存，下一次运行可能重复提醒，并在日志中出现 `git push` 权限错误。

## 7. 测试 Bark 推送

1. 打开仓库顶部的 **Actions**。
2. 如果页面提示启用 workflow，点击 **Enable workflow**。
3. 左侧选择 **辽宁省纪念币预约监控**。
4. 点击 **Run workflow**。
5. 勾选 **只发送 Bark 测试通知（test_push）**，然后运行。
6. 等待任务完成，手机应收到“Bark 测试成功”通知。
7. 如果任务失败，点击任务查看日志：
   - `未配置有效的 BARK_URL`：Secret 未配置或名称不正确。
   - `Bark 推送失败`：检查 Bark 地址是否完整、设备密钥是否有效。
   - `Bark 推送被拒绝`：按 Bark 返回的信息检查设备或服务状态。

测试模式只发送测试通知，不抓取公告，也不修改状态文件。

## 8. 初始化正式监控

1. 再次点击 **Run workflow**。
2. 本次不要勾选 `test_push`。
3. 运行成功后，手机会收到“辽宁省纪念币预约监控已启动”。
4. 日志应显示两个来源：

   - 中国建设银行辽宁省分行
   - 中国建设银行大连市分行

5. 仓库会自动生成并提交 `.monitor-state.json`，提交账号为 `github-actions[bot]`。
6. 后续由 GitHub 自动运行，无需保持电脑开机，也无需自己的服务器。

## 9. Bark 通知类型

| 通知标题 | 触发条件 |
| --- | --- |
| `Bark 测试成功` | 手动运行并勾选 `test_push` |
| `辽宁省纪念币预约监控已启动` | 第一次正式初始化成功 |
| `发现新的纪念币预约公告` | 每日检测发现新公告 |
| `纪念币预约公告更新` | 已记录公告的标题发生变化 |
| `预约即将开始（前10分钟提醒）` | 进入预约开始前 10 分钟窗口且尚未提醒过 |

点击公告类通知可打开对应的建行官方公告。前 10 分钟提醒会包含预约名称、来源、预约开始时间和公告链接。

## 10. 状态文件说明

`.monitor-state.json` 会自动维护，不要手动编辑。简化示例：

```json
{
  "version": 2,
  "initialized": true,
  "last_check_date": "2026-01-13",
  "items": {
    "https://example.com/announcement": {
      "source": "中国建设银行辽宁省分行",
      "title": "公告标题",
      "appointments": [
        {
          "start": "2026-01-13T22:00:00+08:00",
          "label": "纪念币名称",
          "reminded_at": "2026-01-13T21:50:00+08:00"
        }
      ]
    }
  }
}
```

- `last_check_date`：当天是否已经完成公告抓取。
- `appointments[].start`：解析出的预约开始时间，使用北京时间。
- `reminded_at`：前 10 分钟提醒已经成功发送的时间；存在该字段就不会重复提醒。

## 11. 已部署旧版的升级方法

如果仓库中已经有旧版本：

1. 上传并替换 `monitor.py`。
2. 上传并替换 `.github/workflows/monitor.yml`。
3. 上传并替换 `tests/test_monitor.py`。
4. 保留 `sources.json` 和原有 Bark Secret 即可。
5. 不要删除 `.monitor-state.json`，程序会自动升级状态结构并补充预约时间。
6. 手动运行一次正式监控，不勾选 `test_push`。
7. 检查日志是否出现“已补充预约时间”或正常检查完成信息。

## 12. 本地检查（可选）

需要 Python 3.12 或更高版本，不需要安装第三方 Python 包。

只抓取公告并输出结果，不推送、不保存状态：

```powershell
python -B monitor.py --dry-run
```

运行自动化测试：

```powershell
python -B -m unittest discover -s tests -v
```

本地测试 Bark：

```powershell
$env:BARK_URL="你的完整Bark地址"
python -B monitor.py --test-push
Remove-Item Env:BARK_URL
```

不建议在没有配置 `BARK_URL` 的情况下直接运行 `python monitor.py`。

## 13. 常见问题

### Actions 没有自动运行

- 确认 workflow 文件位于默认 `main` 分支。
- 确认 Actions 和 workflow 均已启用。
- GitHub 定时任务可能延迟，不以精确到分钟的方式保证执行。
- 如果 GitHub 因仓库长期不活动暂停定时任务，在 Actions 页面重新启用。

### 每天 08:00 没有抓取公告

- 先检查 Actions 是否有排队或失败任务。
- 建行网站暂时不可访问时会在日志中显示警告；全部来源失败时任务标红并自动重试。
- 当天已经成功抓取后，其他每 5 分钟任务只显示“今日公告检测已完成”，这是正常行为。

### 收到新公告通知，但没有前 10 分钟提醒

- 查看 `.monitor-state.json` 中对应公告是否有 `appointments` 和正确的 `start`。
- 如果公告使用了程序无法识别的日期格式，需要补充解析规则。
- 如果预约开始时间已经过去，不会再发送前 10 分钟提醒。
- 如果 GitHub 将任务延迟到预约开始之后，本次提醒会跳过。

### 出现重复通知

- 检查 `.monitor-state.json` 是否存在并持续更新。
- 检查 Actions 是否有 `git push` 权限错误。
- 不要同时运行多个使用不同状态文件的仓库副本。

### 建行页面出现 TLS 错误

`sources.json` 中两个建行入口的 `legacy_tls: true` 用于兼容建行旧式 TLS 握手，不要删除该配置。

## 14. 安全提示

- Bark 地址就是推送凭证，只放在 GitHub Actions Secrets 中。
- 不要把 Bark 地址提交到仓库、截图公开或写进 issue。
- 如果地址泄露，请在 Bark 中重置设备密钥，并更新 GitHub Secret。
