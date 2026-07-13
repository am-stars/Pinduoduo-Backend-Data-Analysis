# 拼多多商品推广自动分析工具

版本：2.1.3

这是一个运行在 Windows 本机的拼多多截图自动分析工具。它提供本地 Web 管理界面，支持多时段截图文件夹、定时分析、多模态模型读图、HTML 报告生成和飞书机器人发送。

## 快速启动

### Windows 安装版（推荐）

下载并运行 `PDDReportApp-2.1.3-x64-Setup.exe`。安装后从桌面或开始菜单打开，关闭窗口会隐藏到系统托盘，定时任务继续运行。

- 业务文件：`文档\拼多多分析数据`
- 配置数据库：`%LOCALAPPDATA%\PDDReportApp\data\app.db`
- 日志：`%LOCALAPPDATA%\PDDReportApp\logs`

首次运行可迁移旧项目，迁移只复制文件，不会删除原目录。安装包暂未数字签名，Windows 可能显示 SmartScreen 提示。

### 源码启动

双击：

```text
项目启动器开关.bat
```

或手动运行：

```powershell
cd .\pdd_report_app
.\start_app.ps1
```

启动后打开：

```text
http://127.0.0.1:8765
```

## 主要功能

- 多时段文件夹管理，例如 `10.30`、`16.00`、`23.45`
- 每个时段独立设置运行时间、文件夹、启停状态和飞书提示语
- OpenAI-compatible 多模态模型配置与连通测试
- 飞书应用机器人配置与连通测试
- 飞书提示语支持 `{slot}`（时段名）、`{date}`（生成日期）、`{time}`（生成时间）占位符
- 自动生成深度分析报告和总结报告
- 成功分析后归档截图，保留历史报告
- 本机项目启动器开关，可双击启动或关闭服务

## 目录说明

- 程序源码：`pdd_report_app/`
- Web 后端：`pdd_report_app/app/`
- 测试：`pdd_report_app/tests/`
- 本地数据库与日志：`pdd_report_app/data/`，不会提交到 Git
- 业务截图、归档、报告：不会提交到 Git

## 安全说明

请不要提交截图、报告、数据库、日志或任何真实密钥。本仓库的 `.gitignore` 已默认排除这些本地运行数据。

模型和飞书配置建议填写环境变量名，例如 `OPENAI_API_KEY`、`FEISHU_APP_ID`、`FEISHU_APP_SECRET`。如果在界面中直接填写密钥，密钥只会保存在本机数据库中，而本机数据库不会提交到 Git。
