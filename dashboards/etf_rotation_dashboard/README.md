# ETF基金轮动回测看板

这个前端看板参考 `amer_v1/V10_35_public_site` 的信息架构，但内容完全改成 ETF 基金轮动策略：

- 回测总览、收益、回撤、调仓频率
- 策略净值、基准和回撤
- 最新目标持仓和回测当前持仓
- 雪球调仓计划
- ETF 候选池观察
- 基金数据下载质量
- 月度收益矩阵和调仓历史

生成数据：

```powershell
cd E:\openclaw\双动量codex2_v3
python .\etf_rotation_dashboard\build_dashboard.py
```

打开页面：

```text
E:\openclaw\双动量codex2_v3\etf_rotation_dashboard\index.html
```
