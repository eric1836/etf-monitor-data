# ETF 监控数据 · 云端每日更新仓库

本仓库由 GitHub Actions 每日定时运行取数脚本并提交最新数据，页面通过
`raw.githubusercontent.com` 读取本仓库数据文件，**电脑关机不影响更新**。

## 定时计划（北京时间）

| 触发时间 | 作用 |
|---|---|
| 周一至周五 21:30 | 主更新：净值 + 份额 + 两融五项指标（当日已披露） |
| 周一至周五 07:30 | 校正：重取最近窗口，把最新日"初步份额值"替换为交易所确认值 |

> GitHub Actions 的 cron 可能有 0~15 分钟延迟，属正常现象。
> 节假日 / 无新交易日时脚本自动退出，不产生提交。

## 首次配置（一次性，约 10 分钟）

1. **创建公开仓库**（建议名 `etf-monitor-data`），把本目录全部文件按原结构上传
   （GitHub 网页端 Add file → Upload files 支持拖拽整个文件夹；`.github` 隐藏文件夹需用
   git 推送或先上传再网页新建）。
2. **配置密钥**：仓库 Settings → Secrets and variables → Actions → New repository secret
   - Name: `IFIND_TOKEN`
   - Secret: 同花顺 iFinD 的 MCP 密钥（即本机 `mcp_config.json` 中 `auth_token` 的值）
3. **验证**：Actions 页选择 daily-update → Run workflow 手动触发一次，
   观察运行日志；成功后 `data/` 下文件更新时间会变化。

## 数据文件（页面读取）

| 文件 | 内容 |
|---|---|
| `data/etf_flow_data.js` | 模块一：19 只 ETF 份额/净值/净申赎（window.REAL_DATA） |
| `data/margin_data.js` | 模块二：两融余额/占比/买入额/卖出额/成交占比（window.MARGIN_DATA） |

页面读取地址（jsDelivr 或 raw 二选一，raw 最快更新）：

```
https://raw.githubusercontent.com/<你的用户名>/<仓库名>/main/data/etf_flow_data.js
https://raw.githubusercontent.com/<你的用户名>/<仓库名>/main/data/margin_data.js
```

## 注意事项

- `mcp_config.json` 在仓库中仅是占位文件，Actions 运行时会被 Secrets 里的真实密钥覆盖，
  不要把真实密钥直接提交进仓库。
- 若 iFinD 密钥失效，Actions 日志会连续报 `initialize` 失败——去
  https://mcp.51ifind.com 个人中心重新生成密钥并更新 Secrets 即可。
