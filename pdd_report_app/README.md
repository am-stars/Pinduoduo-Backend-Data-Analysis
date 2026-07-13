# 拼多多商品推广自动分析程序

版本：2.1.3

本程序是一个本机常驻 Web 工具，用于按时段自动读取拼多多截图、调用多模态模型生成分析报告，并将报告发送到飞书群。

## 快速启动

Windows 用户推荐安装 GitHub Release 中的 `PDDReportApp-2.1.3-x64-Setup.exe`。安装版自带 Python 运行环境、内嵌管理窗口和系统托盘，不需要手动安装依赖。

安装版数据位置：

- 截图、归档和报告：`文档\拼多多分析数据`
- 数据库：`%LOCALAPPDATA%\PDDReportApp\data\app.db`
- 日志：`%LOCALAPPDATA%\PDDReportApp\logs`

下面的方式用于源码开发运行。

最简单方式：双击根目录下的开关文件：

```text
D:\拼多多数据\项目启动器开关.bat
```

项目未运行时会启动并打开管理页面；项目已运行时会询问是否关闭。

也可以手动启动：

```powershell
cd D:\拼多多数据\pdd_report_app
.\start_app.ps1
```

启动后打开：

```text
http://127.0.0.1:8765
```

## 目录规划

- 输入目录：`D:\拼多多数据\10.30`、`D:\拼多多数据\16.00`、`D:\拼多多数据\23.45`
- 归档目录：`D:\拼多多数据\archive\{slot}\{YYYY-MM-DD}\{HH-mm}`
- 报告目录：`D:\拼多多数据\reports\{slot}\latest`
- 数据库：`D:\拼多多数据\pdd_report_app\data\app.db`

## 必要配置

在 Web 界面中配置模型和飞书。推荐填写环境变量名；如果直接填写密钥，密钥会只保存在本机数据库中，而本机数据库不会提交到 Git。

示例环境变量：

```powershell
$env:OPENAI_API_KEY="你的模型 Key"
$env:FEISHU_APP_ID="飞书应用 App ID"
$env:FEISHU_APP_SECRET="飞书应用 App Secret"
```

模型要求兼容 OpenAI Chat Completions，并支持图片输入。

## 管理后台

新版管理后台分为概览、时段任务、模型配置、飞书发送和运行记录五个区域：

- 每个时段可配置多个每日运行时间，并显示下一次运行时间；程序启动时只补跑当天最近一次遗漏任务。
- 点击“浏览”可打开 Windows 原生文件夹选择窗口，选择后会检查截图数量和最新截图组是否完整。
- 可配置多个 OpenAI-compatible 模型，设置一个全局默认模型，并为具体时段指定覆盖模型。
- 可配置多个飞书应用机器人；每个机器人可以维护多个群，每个时段独立选择需要发送的群。
- 多群发送时单个群失败不会影响其他群，详细结果保存在运行记录和日志中。

升级已有数据库时，程序会自动迁移单时间、当前模型和飞书目标。旧表及历史运行记录会保留，首次升级前仍建议备份 `data/app.db`。

## Windows 开机自启动

确认程序可以正常启动后，可以任选一种方式：

### 方式 1：当前用户启动文件夹

当前已创建快捷方式：

```text
C:\Users\x\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\PDD Report App.lnk
```

该方式不需要管理员权限，用户登录 Windows 后会自动启动本程序。

### 方式 2：任务计划程序

如果需要用 Windows 任务计划程序管理启动，请以管理员 PowerShell 运行：

```powershell
cd D:\拼多多数据\pdd_report_app
.\install_startup_task.ps1
```

这会创建一个 Windows 登录启动任务。不会自动启动任务计划中的分析；分析时段由 Web 页面中的时段配置控制。
