# 从离线演示到第一次自动开工

把仓库放在业务项目之外。例如工具在 `C:/Tools/agent-shift`，测试项目在 `C:/Work/Sample`。以下命令用于 Windows PowerShell，假设已安装 Python 3.14。每个代码块都注明由谁操作。

## 1. 先看流程

在工具目录打开 PowerShell。

```powershell
py -3.14 --version
py -3.14 -B -X utf8 demo.py
py -3.14 -B -X utf8 run_tests.py
```

演示使用临时数据库。看到交班摘要、测试退出码为 0，说明离线流程可用。这里没有真实投递。

## 2. 配置本机

在工具目录首次执行。已有配置时只补缺失项。

```powershell
if (!(Test-Path projects.json)) { Copy-Item projects.example.json projects.json }
```

编辑 projects.json。把 root 改为已有的测试项目绝对路径，name 改为展示名。示例保留三个角色，标题分别为 Sample Manager、Sample Builder、Sample Reviewer。首次保持 silent 为 true、work_wake 为 false。将 `管理/本机/` 加入测试项目的 .gitignore。

在同一个测试项目根目录创建三个独立的 Codex 桌面会话，按上述标题命名。每个会话都让智能体用自己的 PowerShell 执行以下命令。换终端后需要重新定义 $entry。

```powershell
$entry = 'C:/Tools/agent-shift/manage.py'
py -3.14 -B -X utf8 $entry status
```

确认主控、执行、复核都显示「已匹配」。看板路径为项目下的 `管理/本机/制作看板.html`。若未匹配，先查根目录、标题和会话所属项目。不要复制别人的会话 ID 或删除绑定数据库。

## 3. 先静默收信

主控执行：

```powershell
py -3.14 -B -X utf8 $entry send 执行 "通信练习，请读后回复收到"
```

切到执行会话，主动让它查信。把 123 换成刚才那封信的真实编号。

```powershell
py -3.14 -B -X utf8 $entry inbox
py -3.14 -B -X utf8 $entry read 123
py -3.14 -B -X utf8 $entry send 主控 "收到通信练习"
```

主控用 inbox 查回复。到这里已能人工协作，无需开启自动唤醒。

## 制作联测

仅在用户明确允许一次真实唤醒和新建测试文件后继续。会消耗模型额度。使用空闲的本项目会话，保留其原权限。桌面适配器仅支持已验证的 Microsoft Store 版客户端和兼容的 workspace-write、on-request 权限配置。不要为了联测放宽权限。

1. 在 PowerShell 用 `(Get-AppxPackage OpenAI.Codex).InstallLocation` 查安装目录。把目录下的 `app/resources/codex.exe` 完整路径写入 exe，JSON 中可使用正斜杠。
2. 在 projects.json 设置 `"silent": false, "night_only": true, "work_wake": true`。只想自动收信就把 work_wake 保持为 false。旧版本或原来已有监听器的项目先按 [README](README.md) 安全停掉空闲监听器，更新后移走 STOP 再运行 status。监听器启动时读取配置。
3. 让执行会话完成当前轮次，至少空闲两分钟。主控在测试项目根目录执行下面的例子。先确认文件不存在、任务号未使用、无其他夜班。将授权记录替换为用户实际许可。每步成功后才执行下一步。

```powershell
py -3.14 -B -X utf8 $entry report
py -3.14 -B -X utf8 $entry locks
Test-Path ./sample-check.txt
py -3.14 -B -X utf8 $entry create CHECK1 "首次交付" 执行 P1 - "10分钟" "新建 sample-check.txt，内容仅为 CHECK1-OK，回读并提交" 复核
py -3.14 -B -X utf8 $entry grant CHECK1 "仅新建 sample-check.txt，不覆盖" "本次真实授权记录" file:sample-check.txt
$end = (Get-Date).AddMinutes(30).ToString('o')
py -3.14 -B -X utf8 $entry night start $end 1 "本次真实夜班授权记录" CHECK1
py -3.14 -B -X utf8 $entry handoff 执行 CHECK1 "请按任务台验收要求交付"
```

主控应看到「已登记制作唤醒」。没有这句话时检查配置、授权、资源声明、主责及去重状态。旧信不会自动变成制作指令。普通 send、block、只读任务、其他组发信和跨项目兼任都不能触发制作授权。

## 4. 核对是否真的工作

主控执行：

```powershell
py -3.14 -B -X utf8 $entry coord CHECK1
py -3.14 -B -X utf8 $entry report
py -3.14 -B -X utf8 $entry night status
```

| 看见什么 | 下一步 |
|---|---|
| waiting 或 deferred | 查 wake status、客户端版本、空闲时间、依赖、锁和额度。不要重复发信 |
| running 或已读 | 只说明消息在处理，继续看主责 start 和任务状态 |
| done | 普通信只说明已读，制作单需看备注是否核实 start |
| blocked 或 unknown | 查原会话和日志，先确认是否已经写入，不盲目重发 |
| 待复核 | 复核组检查文件和结果，不凭消息通过 |

执行组必须用调度器提供的编号和任务台原值进行 start。开工前更换授权、暂停、资源冲突或班次结束会阻止开工。已投递的制作单 20 分钟未核实开工，监听器会记录阻塞并给主控留信。该时间不限制实际制作时长。

复核组确认文件只有预期内容后执行：

```powershell
Get-Content ./sample-check.txt
py -3.14 -B -X utf8 $entry review CHECK1 通过 "已核对文件和内容"
```

不符合要求时用「返工」并写明差异。只有负责人确认验收后，主控才执行 `py -3.14 -B -X utf8 $entry decide CHECK1 完成 "负责人验收记录"`。班次仍在运行时可用 `night stop` 提前结束。截止只停止新提醒和该班次新的制作开工，不强杀已经运行的会话。最后核查 report、locks 和 night status。

更多用法见 [操作手册](OPERATIONS.md)。如果智能体不能直接访问其他会话，让它按角色整理可复制的命令并说明哪些状态还未验证。
