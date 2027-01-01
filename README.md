# Agent Shift

**第一次使用？** 把下方这句话发给你的智能体。也可自己阅读 [分步使用指南](QUICKSTART.md) 和 [智能体引导流程](AGENTS.md)。

> 请先阅读本仓库 AGENTS.md 和 QUICKSTART.md。带我跑一次离线演示，然后一次一步帮我接入自己的项目。先保持静默，不要自动启动真实任务。

**跨会话协作与限时夜班值守** · Windows · Python 3.14 · MIT

让多个独立 Codex 桌面会话共用本地信箱、任务表和写入登记。主控指定本班任务、截止时间和提醒次数，监听器检查收件状态，到点停止新提醒并记录未完成事项。每个项目使用独立的 SQLite 数据库和 HTML 看板。

Local coordination for Codex desktop sessions. Includes scoped write claims, review gates, a time-bounded inbox watcher, and a handover report. No hosted service required. The desktop adapter is experimental.

## 先运行离线演示

无需登录，也不会唤醒真实会话。在仓库目录用 PowerShell 执行

```powershell
py -3.14 -B -X utf8 demo.py
py -3.14 -B -X utf8 run_tests.py
```

演示创建三个虚构身份，走完交接、阅读、执行、复核和交班。结尾显示「待负责人验收」，临时数据库随即清除。测试使用标准库，桌面投递由模拟对象代替。请勿以 Python 优化模式运行测试。

## 连接自己的项目

1. 将本仓库放到项目目录之外。准备一个已有的本地项目，例如 `C:/Work/Sample`。将 `管理/本机/` 加入该项目的 Git 忽略清单，避免私有消息进入版本库。
2. 在仓库目录确认没有已有配置后执行 `Copy-Item projects.example.json projects.json`。修改根目录、项目名称和会话标题。每个角色对应一组唯一的标题别名。主控的角色键固定为「主控」。不要从陌生项目复制本机配置。
3. 在同一项目根目录创建独立桌面会话，按示例分别命名为 Sample Manager、Sample Builder、Sample Reviewer。每个会话都在自己的终端环境里运行以下命令，按实际安装位置调整路径。

```powershell
$entry = 'C:/Tools/agent-shift/manage.py'
py -3.14 -B -X utf8 $entry status
```

首次匹配会固定本机身份。标题重复、会话换号或项目路径重叠时停止匹配。命令依赖桌面提供的 CODEX_THREAD_ID 以及本机 .codex 中的会话索引。请勿伪造身份。先在静默模式确认角色匹配和收发，再考虑启用提醒。

## 一次交接

以下命令分别在对应会话执行，每个会话都要先定义上面的 $entry。主控登记任务并发送静默消息。

```powershell
py -3.14 -B -X utf8 $entry create A1 "检查样本" 执行 P1 - 15m "提供检查记录" 复核
py -3.14 -B -X utf8 $entry send 执行 "A1 请检查已有样本"
```

执行会话查看信箱。确认内容后将下面的数字换成真实信件编号。只读任务无需写入授权。

```powershell
py -3.14 -B -X utf8 $entry inbox
py -3.14 -B -X utf8 $entry read 2
py -3.14 -B -X utf8 $entry start A1
py -3.14 -B -X utf8 $entry submit A1 "已检查" "已有证据的实际路径"
```

复核会话核实证据后执行 `review A1 通过 "核对结果"` 或 `review A1 返工 "发现的问题"`。主控在负责人明确验收后才登记 `decide A1 完成 "决定依据"`。各方可查看 `report`、`locks` 和项目下的 `管理/本机/制作看板.html`。普通 submit 的证据字段由人核实。委托流程的 deliver 会校验本地文件及摘要。

## 夜班

默认配置 `silent: true` 不启动监听，也不使用模型。可在静默模式用 0 次预算登记值班，手动查询交班状态。限时自动提醒需要以下设置。

- 仅在受信任的 Windows 桌面环境使用。填入本机真实的 Microsoft Store 版 Codex 安装路径，示例格式为 `C:/Program Files/WindowsApps/OpenAI.Codex_<本机版本>/app/resources/codex.exe`。在 projects.json 中设 `silent: false` 和 `night_only: true`。
- 每个项目的 daily 是滚动 24 小时提醒尝试上限，tokens 是预估输入上限。每次按 200000 输入 Token 预留。真实调用会消耗账户额度，估算无法保证实际费用。项目配置变更后应按下方方式停止并重新启动监听。
- 在主控会话登记已获授权且已创建的任务。以下示例设置两小时后交班。先登记再交接，旧信不会自动补发。

```powershell
$end = (Get-Date).AddHours(2).ToString('o')
py -3.14 -B -X utf8 $entry night start $end 2 "本次授权记录编号" A1
py -3.14 -B -X utf8 $entry handoff 执行 A1 "已有任务的资料已就绪，请查收"
py -3.14 -B -X utf8 $entry night status
```

仅主控可管理夜班。时间必须包含时区。监听器约每 15 秒检查一次，按任务号、收件角色、活动状态、重复记录和预算过滤。夜班结束或主控执行 `night stop` 后保留原信，停止新提醒。交班摘要存于数据库，可用 `night status` 查询，另输出 `管理/本机/shift-report.json`。已提交待验收的工作仍列在交班报告中。已经运行的独立会话不会被强行终止。

默认仅提醒收信。可选的 `work_wake` 支持主控先登记写入授权，再唤醒本项目主责会话直接接手，按任务日志核实开工。详见[制作联测](QUICKSTART.md#制作联测)。不会自动批准、主动接管编辑器或保证唤醒成功。电脑睡眠、断电或监听器退出时无法继续，恢复后先检查原信、任务及时间，不补发已过期的提醒。

使用 `wake status` 检查健康。主控可以用 `wake pause` 暂停提醒、`wake run` 恢复。要退出后台进程，在项目根目录创建 `管理/本机/STOP` 空文件，确认监听器已停止。维护结束后移走该文件再运行 status。默认不安装计划任务。主要面向限时班次，班次关闭后须重新登记下一班。

## 协作规则

- [操作手册](OPERATIONS.md) 涵盖写入冲突、讨论、委托、回执和夜班中断。
- [主控独立审议员](agents/proposal_critic.toml) 是可选的单个角色模板。只在主控使用的配置范围内启用。系统不会自动加载其他会话的角色。
- [安全与兼容性](SECURITY.md) 说明桌面版本依赖、日志位置和信任边界。

## 许可

[MIT](LICENSE)，允许商用、修改和再分发。分发软件或其实质部分时保留版权与许可声明。桌面连接层的来源及 MIT 声明见 [第三方说明](THIRD_PARTY_NOTICES.md)。使用外部产品仍需遵守相应服务条款。
