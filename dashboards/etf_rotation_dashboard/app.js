const data = window.ETF_ROTATION_DASHBOARD_DATA;
const app = document.querySelector("#app");

const fmtPct = (value, digits = 2, sign = false) => {
  const n = Number(value || 0);
  return `${sign && n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
};
const fmtMoney = (value) => {
  const n = Number(value || 0);
  if (Math.abs(n) >= 10000) return `${(n / 10000).toFixed(2)}万`;
  return n.toFixed(0);
};
const html = (value) => String(value ?? "").replace(/[&<>"']/g, (m) => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
}[m]));

let candidateQuery = "";
let categoryFilter = "全部";
let detailPayloads = {};

function metricCard(label, value, note = "", detailKey = "") {
  const attrs = detailKey ? ` data-detail="${html(detailKey)}" tabindex="0"` : "";
  return `<article class="metric-card detail-trigger"${attrs}><span>${html(label)}</span><strong>${html(value)}</strong><small>${html(note)}</small></article>`;
}

function mini(label, value, detailKey = "") {
  const attrs = detailKey ? ` data-detail="${html(detailKey)}" tabindex="0"` : "";
  return `<div class="mini detail-trigger"${attrs}><span>${html(label)}</span><strong>${html(value)}</strong></div>`;
}

function actionButton(label, mode) {
  return `<button class="action-button" type="button" data-update-mode="${html(mode)}">${html(label)}</button>`;
}

function pushButton(label) {
  return `<button class="action-button secondary-action" type="button" data-push-feishu>${html(label)}</button>`;
}

function detail(type, title, value = {}) {
  return { type, title, value };
}

function n(value, fallback = 0) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function moneyText(value) {
  return Number.isFinite(Number(value)) ? fmtMoney(value) : html(value || "-");
}

function notice(text, tone = "") {
  return `<div class="detail-notice ${tone}">${html(text)}</div>`;
}

function kpiGrid(items) {
  return `<div class="detail-kpis">${items.map((item) => `
    <div class="detail-kpi">
      <span>${html(item.label)}</span>
      <strong>${html(item.value)}</strong>
      ${item.note ? `<small>${html(item.note)}</small>` : ""}
    </div>
  `).join("")}</div>`;
}

function detailTable(headers, rows, empty = "暂无数据") {
  if (!rows?.length) return notice(empty);
  return `<div class="detail-table-wrap"><table class="detail-table">
    <thead><tr>${headers.map((item) => `<th>${html(item)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>`;
}

function barList(items, options = {}) {
  if (!items?.length) return notice(options.empty || "暂无数据");
  const max = Math.max(...items.map((item) => Math.abs(n(item.value))), 1);
  return `<div class="detail-bars">${items.map((item) => {
    const value = n(item.value);
    const width = Math.max(2, Math.abs(value) / max * 100);
    const cls = value < 0 ? "negative" : "positive";
    return `<div class="detail-bar-row">
      <div class="detail-bar-label"><strong>${html(item.label)}</strong><span>${html(item.note || "")}</span></div>
      <div class="detail-bar-track"><i class="${cls}" style="width:${width}%"></i></div>
      <b class="${cls}">${html(item.display ?? value)}</b>
    </div>`;
  }).join("")}</div>`;
}

function flowLine(steps) {
  return `<div class="detail-flow">${steps.map((step) => `
    <div class="detail-step ${step.done === false ? "pending" : ""}">
      <i></i>
      <div><strong>${html(step.title)}</strong><span>${html(step.text || "")}</span></div>
    </div>
  `).join("")}</div>`;
}

function section(title, body, note = "") {
  return `<section class="detail-section">
    <div class="detail-section-head"><h4>${html(title)}</h4>${note ? `<span>${html(note)}</span>` : ""}</div>
    ${body}
  </section>`;
}

function renderHolding(item) {
  return [
    kpiGrid([
      { label: "代码", value: item.symbol || "-" },
      { label: "权重", value: fmtPct(item.weight, 0) },
      { label: "类别", value: item.category || "-" },
    ]),
    section("配置含义", barList([{ label: item.name || item.symbol || "持仓", value: n(item.weight), display: fmtPct(item.weight, 0), note: "目标组合中的仓位占比" }])),
  ].join("");
}

function renderChange(item) {
  const delta = n(item.delta);
  return [
    kpiGrid([
      { label: "方向", value: delta >= 0 ? "买入/加仓" : "卖出/减仓" },
      { label: "当前", value: fmtPct(item.current, 0) },
      { label: "目标", value: fmtPct(item.target, 0) },
      { label: "变化", value: fmtPct(delta, 0, true) },
    ]),
    section("调仓路径", flowLine([
      { title: "当前仓位", text: `${item.name || item.symbol || "-"} ${fmtPct(item.current, 0)}` },
      { title: delta >= 0 ? "提高仓位" : "降低仓位", text: `变化 ${fmtPct(delta, 0, true)}` },
      { title: "目标仓位", text: `${fmtPct(item.target, 0)}` },
    ])),
  ].join("");
}

function renderCandidate(item) {
  return [
    kpiGrid([
      { label: "排名", value: item.rank ? `#${item.rank}` : "-" },
      { label: "20日", value: fmtPct(item.ret20, 2, true) },
      { label: "60日", value: fmtPct(item.ret60, 2, true) },
      { label: "125日", value: fmtPct(item.ret125, 2, true) },
      { label: "63日波动", value: fmtPct(item.vol63, 2) },
      { label: "状态", value: item.held ? "目标持仓" : "候选观察" },
    ]),
    section("动量过程线", barList([
      { label: "20日收益", value: n(item.ret20), display: fmtPct(item.ret20, 2, true) },
      { label: "60日收益", value: n(item.ret60), display: fmtPct(item.ret60, 2, true) },
      { label: "125日收益", value: n(item.ret125), display: fmtPct(item.ret125, 2, true) },
      { label: "综合得分", value: n(item.score), display: n(item.score).toFixed(2), note: "用于排序的模型分" },
    ])),
  ].join("");
}

function renderTrade(item) {
  return [
    kpiGrid([
      { label: "日期", value: item.date || "-" },
      { label: "方向", value: item.direction || "-" },
      { label: "价格", value: item.price || "-" },
      { label: "金额", value: moneyText(item.amount) },
    ]),
    section("交易明细", detailTable(["字段", "值"], [
      ["名称", html(item.name || "-")],
      ["代码", html(item.symbol || "-")],
      ["数量", html(item.shares || item.quantity || "-")],
      ["权重", html(item.weight === undefined ? "-" : fmtPct(item.weight, 2))],
    ])),
  ].join("");
}

function renderMetrics(value) {
  return [
    kpiGrid([
      { label: "总收益", value: fmtPct(value.totalReturn), note: `${fmtMoney(value.initialCapital)} -> ${fmtMoney(value.finalValue)}` },
      { label: "年化收益", value: fmtPct(value.annualReturn), note: `基准 ${fmtPct(value.benchmarkAnnual)}` },
      { label: "最大回撤", value: fmtPct(value.maxDrawdown), note: `最长 ${value.maxDdDuration || "-"} 天` },
      { label: "Sharpe", value: n(value.sharpe).toFixed(3), note: `Sortino ${n(value.sortino).toFixed(3)}` },
      { label: "胜率", value: fmtPct(value.winRate), note: `盈亏比 ${n(value.profitLossRatio).toFixed(2)}` },
      { label: "调仓频率", value: `${n(value.avgWeeklyRebalances).toFixed(2)}次/周`, note: `交易 ${value.totalTrades || 0} 笔` },
    ]),
    section("收益与风险拆解", barList([
      { label: "策略年化", value: n(value.annualReturn), display: fmtPct(value.annualReturn) },
      { label: "基准年化", value: n(value.benchmarkAnnual), display: fmtPct(value.benchmarkAnnual) },
      { label: "最大回撤", value: n(value.maxDrawdown), display: fmtPct(value.maxDrawdown) },
      { label: "胜率", value: n(value.winRate), display: fmtPct(value.winRate) },
    ])),
  ].join("");
}

function renderSignal(value) {
  const state = value.state || {};
  return [
    kpiGrid([
      { label: "信号日", value: value.signalDate || "-" },
      { label: "执行日", value: value.execDate || "-" },
      { label: "市场状态", value: value.marketStatus || "-" },
      { label: "综合得分", value: n(state.avgScore).toFixed(3) },
      { label: "市场宽度", value: fmtPct(state.breadth || 0) },
      { label: "进攻预算", value: fmtPct(state.attackBudget || 0, 0) },
    ]),
    section("信号生成流程", flowLine([
      { title: "读取基金池行情", text: `最新信号日 ${value.signalDate || "-"}` },
      { title: "计算动量与市场状态", text: `市场宽度 ${fmtPct(state.breadth || 0)}，综合得分 ${n(state.avgScore).toFixed(3)}` },
      { title: "生成目标持仓", text: state.rebalanceSignal ? "本期触发调仓" : "本期未触发强制调仓" },
      { title: "计划执行", text: `执行日 ${value.execDate || "-"}` },
    ])),
    section("强势候选", detailTable(["代码", "名称", "得分", "分类"], (value.topScores || []).map((row) => [
      html(row[0] || "-"), html(row[1] || "-"), html(row[2] ?? "-"), html(row[3] || "-"),
    ]), "暂无候选数据")),
  ].join("");
}

function renderDataHealth(value) {
  return [
    kpiGrid([
      { label: "覆盖率", value: `${n(value.freshCoveragePct).toFixed(0)}%` },
      { label: "基金池", value: value.poolSize || 0 },
      { label: "缓存命中", value: value.cachedCount || 0 },
      { label: "失败", value: value.failedCount || 0 },
      { label: "最新数据日", value: value.referenceLatestDate || "-" },
      { label: "质量提示", value: `${(value.qualityIssueCodes || []).length} 个` },
    ]),
    section("数据处理过程", flowLine([
      { title: "基金池读取", text: `共 ${value.poolSize || 0} 个标的` },
      { title: "行情补齐", text: `成功下载 ${value.successCount || 0}，缓存复用 ${value.cachedCount || 0}` },
      { title: "数据日期校验", text: `预期 ${value.expectedLatestDate || "-"}，实际 ${value.referenceLatestDate || "-"}` },
      { title: "质量检查", text: `提示 ${(value.qualityIssueCodes || []).length} 个，失败 ${(value.failedCodes || []).length} 个` },
    ])),
    section("来源分布", barList(Object.entries(value.sourceCounts || {}).map(([label, count]) => ({ label, value: count, display: count })))),
    section("质量提示标的", fundTable(value.qualityIssueCodes || []), "点击具体标的可在候选池继续核对"),
  ].join("");
}

function fundTable(items) {
  return detailTable(["代码", "名称"], (items || []).map((item) => [html(item.symbol || "-"), html(item.name || "-")]), "暂无标的");
}

function renderXueqiu(value) {
  return [
    kpiGrid([
      { label: "组合代码", value: value.portfolioCode || "-" },
      { label: "信号日", value: value.signalDate || data.signal.signalDate || "-" },
      { label: "执行日", value: value.execDate || data.signal.execDate || "-" },
      { label: "变更条数", value: value.changeCount || 0 },
      { label: "买入", value: value.buyCount || 0 },
      { label: "卖出", value: value.sellCount || 0 },
    ]),
    section("调仓过程", flowLine([
      { title: "读取当前雪球组合", text: value.portfolioCode ? `组合 ${value.portfolioCode}` : "还未配置雪球组合代码" },
      { title: "比较模型目标持仓", text: `发现 ${value.changeCount || 0} 条变化` },
      { title: "生成提交计划", text: `买入 ${value.buyCount || 0} 条，卖出 ${value.sellCount || 0} 条` },
    ])),
    section("变更明细", detailTable(["名称", "代码", "当前", "目标", "变化"], (value.changes || []).map((item) => [
      html(item.name || "-"), html(item.symbol || "-"), html(fmtPct(item.current, 0)), html(fmtPct(item.target, 0)), `<b class="${n(item.delta) >= 0 ? "positive" : "negative"}">${html(fmtPct(item.delta, 0, true))}</b>`,
    ]), "最新信号没有需要提交的调仓变化")),
  ].join("");
}

function renderMonth(value) {
  return [
    kpiGrid([
      { label: "月份", value: value.label },
      { label: "收益率", value: value.value === undefined ? "-" : fmtPct(value.value, 2, true) },
      { label: "年度", value: value.year },
    ]),
    section("同年收益过程", barList(value.months.map((item) => ({
      label: item.month,
      value: item.value === undefined ? 0 : item.value,
      display: item.value === undefined ? "-" : fmtPct(item.value, 2, true),
    })))),
  ].join("");
}

function renderHistory(value) {
  return [
    kpiGrid([
      { label: "日期", value: value.date || "-" },
      { label: "持仓数", value: value.count || 0 },
      { label: "总仓位", value: fmtPct(value.gross || 0, 0) },
    ]),
    section("当期持仓", detailTable(["名称", "代码", "权重"], (value.holdings || []).map((item) => [
      html(item.name || "-"), html(item.symbol || "-"), html(fmtPct(item.weight, 0)),
    ]), "暂无历史持仓")),
  ].join("");
}

function renderExplanation(item) {
  return [
    kpiGrid([
      { label: "代码", value: item.symbol || "-" },
      { label: "权重", value: fmtPct(item.weight, 0) },
      { label: "排名", value: item.rank ? `#${item.rank}` : "-" },
      { label: "得分", value: n(item.score).toFixed(2) },
      { label: "角色", value: item.role || "-" },
      { label: "波动", value: fmtPct(item.vol63, 2) },
    ]),
    section("评分构成", barList([
      { label: "20日收益", value: n(item.ret20), display: fmtPct(item.ret20, 2, true) },
      { label: "60日收益", value: n(item.ret60), display: fmtPct(item.ret60, 2, true) },
      { label: "125日收益", value: n(item.ret125), display: fmtPct(item.ret125, 2, true) },
      { label: "综合得分", value: n(item.score), display: n(item.score).toFixed(2) },
    ])),
    section("入选原因", (item.reasons || []).map((reason) => `<p class="detail-reason">${html(reason)}</p>`).join("") || notice("暂无原因说明")),
    section("风险提示", detailTable(["类型", "说明"], [
      ["得分", html(item.scoreNote || "-")],
      ["风险", html(item.riskNote || "-")],
    ])),
  ].join("");
}

function renderRunResult(result) {
  const steps = (result.steps || []).map((step, index) => ({
    title: index === 0 ? "运行模型" : "重建看板",
    text: `${step.ok ? "成功" : "失败"}，耗时 ${step.elapsed_seconds || 0}s`,
    done: step.ok,
  }));
  return [
    kpiGrid([
      { label: "结果", value: result.ok ? "完成" : "失败" },
      { label: "模式", value: result.mode || "-" },
      { label: "耗时", value: `${result.elapsed_seconds || 0}s` },
      { label: "数据日", value: result.data?.range_end || result.data?.generated_hint || "-" },
    ]),
    section("运行过程", flowLine(steps.length ? steps : [{ title: "等待结果", text: result.message || "-" }])),
    result.steps?.some((step) => !step.ok) ? section("失败日志", `<pre class="detail-log">${html(result.steps.find((step) => !step.ok)?.output_tail || result.message || "暂无日志")}</pre>`) : "",
  ].join("");
}

function renderPushResult(result) {
  return [
    kpiGrid([
      { label: "结果", value: result.ok ? "推送成功" : "推送失败" },
      { label: "HTTP", value: result.http_status || "-" },
      { label: "飞书返回", value: result.parsed?.msg || result.message || "-" },
    ]),
    section("发送内容预览", `<pre class="detail-log">${html(result.preview || "暂无预览")}</pre>`),
    result.ok ? "" : section("处理建议", notice(result.parsed?.msg === "Key Words Not Found" ? "飞书机器人启用了关键词安全校验，请在飞书机器人安全设置里添加关键词：ETF轮动 或 今日调仓。" : "请检查飞书 Webhook、关键词或签名配置。", "warning")),
  ].join("");
}

function renderDetail(item) {
  if (!item) return notice("暂无明细");
  const value = item.value || {};
  const map = {
    holding: renderHolding,
    change: renderChange,
    candidate: renderCandidate,
    trade: renderTrade,
    metrics: renderMetrics,
    signal: renderSignal,
    dataHealth: renderDataHealth,
    xueqiu: renderXueqiu,
    month: renderMonth,
    history: renderHistory,
    explanation: renderExplanation,
  };
  if (map[item.type]) return map[item.type](value);
  if (item.type === "dataSuccess") return renderDataHealth({ ...data.dataHealth, ...value });
  if (item.type === "dataLatest") return renderDataHealth(data.dataHealth);
  if (item.type === "dataSource") return section("来源分布", barList(Object.entries(value || {}).map(([label, count]) => ({ label, value: count, display: count }))));
  if (item.type === "fundList") return section(item.title || "标的列表", fundTable(value));
  return section("明细", detailTable(["字段", "值"], Object.entries(value).map(([key, val]) => [html(key), html(Array.isArray(val) || typeof val === "object" ? JSON.stringify(val) : val)])));
}

function showModal(title, content, options = {}) {
  let modal = document.querySelector("#detailModal");
  if (!modal) {
    modal = document.createElement("div");
    modal.id = "detailModal";
    modal.className = "modal-backdrop";
    modal.innerHTML = `
      <div class="modal-panel">
        <div class="modal-head"><h3></h3><button class="modal-close" type="button">关闭</button></div>
        <div class="modal-body"></div>
      </div>
    `;
    document.body.appendChild(modal);
    modal.querySelector(".modal-close").addEventListener("click", () => modal.classList.remove("show"));
    modal.addEventListener("click", (event) => {
      if (event.target === modal) modal.classList.remove("show");
    });
  }
  modal.querySelector("h3").textContent = title;
  const body = modal.querySelector(".modal-body");
  if (options.text) body.textContent = content;
  else body.innerHTML = content;
  modal.classList.add("show");
}

async function runUpdate(mode) {
  const title = mode === "xueqiu" ? "雪球调仓计划更新" : "全局模型更新";
  showModal(title, notice("正在运行，请不要重复点击。全量更新可能需要几分钟..."));
  try {
    const resp = await fetch("/api/admin/run-update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    const result = await resp.json();
    showModal(title, renderRunResult(result));
    if (result.ok) {
      setTimeout(() => window.location.reload(), 1200);
    }
  } catch (error) {
    showModal(title, notice(`请求失败：${error.message || error}`, "warning"));
  }
}

async function pushFeishu() {
  const title = "推送飞书";
  showModal(title, notice("正在整理最新调仓结果并推送到飞书..."));
  try {
    const resp = await fetch("/api/admin/push-feishu", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: "网页按钮" }),
    });
    const result = await resp.json();
    showModal(title, renderPushResult(result));
  } catch (error) {
    showModal(title, notice(`请求失败：${error.message || error}`, "warning"));
  }
}

function drawChart(canvasId, series, options = {}) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const cssHeight = Number(canvas.getAttribute("height") || 300);
  canvas.width = Math.max(360, rect.width * dpr);
  canvas.height = cssHeight * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  const width = canvas.width / dpr;
  const height = canvas.height / dpr;
  const pad = { left: 50, right: 18, top: 18, bottom: 30 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const values = series.flatMap((item) => item.points.map((point) => Number(point[item.key]))).filter(Number.isFinite);
  const min = Math.min(...values, options.zero ? 0 : Infinity);
  const max = Math.max(...values, options.zero ? 0 : -Infinity);
  const spread = max - min || 1;
  const yMin = min - spread * 0.08;
  const yMax = max + spread * 0.08;

  ctx.clearRect(0, 0, width, height);
  ctx.font = "12px Microsoft YaHei UI";
  ctx.strokeStyle = "rgba(24,34,29,.11)";
  ctx.fillStyle = "rgba(24,34,29,.58)";
  for (let i = 0; i <= 4; i += 1) {
    const y = pad.top + (plotH * i) / 4;
    const value = yMax - ((yMax - yMin) * i) / 4;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
    ctx.fillText(options.percent ? `${value.toFixed(0)}%` : value.toFixed(2), 4, y + 4);
  }

  const toX = (index, points) => pad.left + (plotW * index) / Math.max(points.length - 1, 1);
  const toY = (value) => pad.top + plotH - ((value - yMin) / (yMax - yMin || 1)) * plotH;
  series.forEach((item) => {
    ctx.beginPath();
    ctx.lineWidth = item.width || 2.4;
    ctx.strokeStyle = item.color;
    item.points.forEach((point, index) => {
      const x = toX(index, item.points);
      const y = toY(Number(point[item.key]));
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
  });

  const first = series[0]?.points?.[0]?.date || "";
  const last = series[0]?.points?.at(-1)?.date || "";
  ctx.fillStyle = "rgba(24,34,29,.58)";
  ctx.fillText(first, pad.left, height - 8);
  ctx.fillText(last, width - pad.right - ctx.measureText(last).width, height - 8);
}

function holdingRows(items) {
  if (!items?.length) return `<div class="empty">暂无持仓</div>`;
  const max = Math.max(...items.map((item) => Number(item.weight || 0)), 1);
  return items.map((item) => {
    const key = `holding:${item.symbol}`;
    detailPayloads[key] = detail("holding", `${item.name} ${item.symbol}`, item);
    return `
    <div class="holding-row detail-trigger" data-detail="${html(key)}" tabindex="0">
      <div class="name"><strong>${html(item.name)}</strong><span>${html(item.symbol)} · ${html(item.category)}</span></div>
      <div class="bar"><i style="width:${Number(item.weight || 0) / max * 100}%"></i></div>
      <div class="pct">${fmtPct(item.weight, 0)}</div>
    </div>
  `;
  }).join("");
}

function changeRows(changes) {
  if (!changes?.length) return `<div class="empty">最新信号没有需要提交的调仓变化</div>`;
  return changes.map((item, index) => {
    const action = Number(item.delta || 0) > 0 ? "buy" : "sell";
    const key = `change:${index}`;
    detailPayloads[key] = detail("change", `${item.name || item.symbol || "调仓变化"}`, item);
    return `
      <div class="change-row detail-trigger" data-detail="${html(key)}" tabindex="0">
        <div class="name"><strong>${action === "buy" ? "调入/加仓" : "卖出/减仓"} ${html(item.name)}</strong><span>${html(item.symbol)}：${fmtPct(item.current, 0)} → ${fmtPct(item.target, 0)}</span></div>
        <div class="delta ${action}">${fmtPct(item.delta, 0, true)}</div>
      </div>
    `;
  }).join("");
}

function tradeRows(trades) {
  if (!trades?.length) return `<div class="empty">暂无成交记录</div>`;
  return trades.map((item, index) => {
    const key = `trade:${index}`;
    detailPayloads[key] = detail("trade", `${item.date} ${item.name}`, item);
    return `
    <div class="trade-row detail-trigger" data-detail="${html(key)}" tabindex="0">
      <div class="name"><strong>${html(item.direction)} ${html(item.name)}</strong><span>${html(item.symbol)} · ${html(item.date)} · 价格 ${html(item.price)}</span></div>
      <div>${fmtMoney(item.amount)}</div>
    </div>
  `;
  }).join("");
}

function monthlyTable() {
  const matrix = data.monthly.matrix || {};
  const years = Object.keys(matrix).sort((a, b) => Number(b) - Number(a));
  const months = ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "12"];
  return `
    <table>
      <thead><tr><th>年份</th>${months.map((m) => `<th>${m}</th>`).join("")}<th>全年</th></tr></thead>
      <tbody>${years.map((year) => `
        <tr>
          <th>${year}</th>
          ${months.map((month) => {
            const value = matrix[year][month];
            const cls = value === undefined ? "" : value >= 0 ? "positive" : "negative";
            const key = `month:${year}-${month}`;
            detailPayloads[key] = detail("month", `${year}-${month} 月度收益`, {
              year,
              month,
              label: `${year}-${month}`,
              value,
              months: months.map((m) => ({ month: `${year}-${m}`, value: matrix[year][m] })),
            });
            return `<td class="${cls} detail-trigger" data-detail="${html(key)}" tabindex="0">${value === undefined ? "-" : fmtPct(value, 2, true)}</td>`;
          }).join("")}
          ${(() => {
            const key = `month:${year}-annual`;
            detailPayloads[key] = detail("month", `${year} 全年收益`, {
              year,
              month: "全年",
              label: `${year} 全年`,
              value: data.monthly.annual[year] || 0,
              months: months.map((m) => ({ month: `${year}-${m}`, value: matrix[year][m] })),
            });
            return `<td class="${(data.monthly.annual[year] || 0) >= 0 ? "positive" : "negative"} detail-trigger" data-detail="${html(key)}" tabindex="0">${fmtPct(data.monthly.annual[year] || 0, 2, true)}</td>`;
          })()}
        </tr>
      `).join("")}</tbody>
    </table>
  `;
}

function candidateCards() {
  const query = candidateQuery.trim().toUpperCase();
  const rows = data.candidates.filter((item) => {
    const text = `${item.symbol} ${item.name} ${item.category}`.toUpperCase();
    const categoryOk = categoryFilter === "全部" || item.category === categoryFilter || (categoryFilter === "当前持仓" && item.held);
    return categoryOk && (!query || text.includes(query));
  });
  return rows.map((item) => {
    const key = `candidate:${item.symbol}`;
    detailPayloads[key] = detail("candidate", `${item.name} ${item.symbol}`, item);
    return `
    <article class="candidate-card detail-trigger" data-detail="${html(key)}" tabindex="0">
      <div class="rank">${item.rank}</div>
      <div class="name"><strong>${html(item.name)}</strong><span>${html(item.symbol)} · ${html(item.category)} · 最新 ${html(item.latestDate)}</span></div>
      <span class="pill">20日 ${fmtPct(item.ret20, 2, true)}</span>
      <span class="pill">60日 ${fmtPct(item.ret60, 2, true)}</span>
      <span class="pill">125日 ${fmtPct(item.ret125, 2, true)}</span>
      <span class="pill">${item.held ? "目标持仓" : "候选观察"}</span>
    </article>
  `;
  }).join("") || `<div class="empty">没有匹配的 ETF</div>`;
}

function holdingExplanationCards() {
  const items = data.holdingExplanations || [];
  if (!items.length) return `<div class="empty">暂无持仓解释数据</div>`;
  return items.map((item) => {
    const key = `explain:${item.symbol}`;
    detailPayloads[key] = detail("explanation", `${item.name} 配置解释`, item);
    return `
    <article class="explain-card detail-trigger ${Number(item.weight || 0) >= 20 ? "core" : ""}" data-detail="${html(key)}" tabindex="0">
      <div class="explain-head">
        <div>
          <strong>${html(item.name)}</strong>
          <span>${html(item.symbol)} · ${html(item.category)} · ${html(item.role)}</span>
        </div>
        <div class="explain-weight">${fmtPct(item.weight, 0)}</div>
      </div>
      <div class="score-strip">
        <span>候选排名 <b>${item.rank ? `#${item.rank}` : "-"}</b></span>
        <span>展示分 <b>${Number(item.score || 0).toFixed(2)}</b></span>
        <span>20日 <b class="${Number(item.ret20 || 0) >= 0 ? "positive" : "negative"}">${fmtPct(item.ret20, 2, true)}</b></span>
        <span>60日 <b class="${Number(item.ret60 || 0) >= 0 ? "positive" : "negative"}">${fmtPct(item.ret60, 2, true)}</b></span>
        <span>125日 <b class="${Number(item.ret125 || 0) >= 0 ? "positive" : "negative"}">${fmtPct(item.ret125, 2, true)}</b></span>
        <span>63日波动 <b>${fmtPct(item.vol63, 2)}</b></span>
      </div>
      <div class="reason-list">
        ${(item.reasons || []).map((reason) => `<p>${html(reason)}</p>`).join("")}
      </div>
      <div class="explain-note">
        <span>${html(item.scoreNote)}</span>
        <span>${html(item.riskNote)}</span>
      </div>
    </article>
  `;
  }).join("");
}

function render() {
  detailPayloads = {};
  const m = data.metrics;
  const signal = data.signal.state || {};
  const categories = ["全部", "当前持仓", ...new Set(data.candidates.map((item) => item.category))];
  detailPayloads.metrics = detail("metrics", "绩效指标详情", data.metrics);
  detailPayloads.signal = detail("signal", "信号状态详情", data.signal);
  detailPayloads.dataHealth = detail("dataHealth", "基金数据质量详情", data.dataHealth);
  detailPayloads.dataSuccess = detail("dataSuccess", "数据下载流程", { successCount: data.dataHealth.successCount, cachedCount: data.dataHealth.cachedCount, poolSize: data.dataHealth.poolSize, sourceCounts: data.dataHealth.sourceCounts });
  detailPayloads.dataLatest = detail("dataLatest", "最新数据日期核对", { referenceLatestDate: data.dataHealth.referenceLatestDate, expectedLatestDate: data.dataHealth.expectedLatestDate, runTime: data.dataHealth.runTime });
  detailPayloads.dataSource = detail("dataSource", "数据来源分布", data.dataHealth.sourceCounts || {});
  detailPayloads.dataQuality = detail("fundList", "质量提示标的", data.dataHealth.qualityIssueCodes || []);
  detailPayloads.dataFallback = detail("fundList", "备用源标的", data.dataHealth.fallbackCodes || []);
  detailPayloads.dataFailed = detail("fundList", "失败标的", data.dataHealth.failedCodes || []);
  detailPayloads.xueqiu = detail("xueqiu", "雪球调仓计划详情", data.xueqiu);
  app.className = "shell";
  app.innerHTML = `
    <header class="topbar">
      <div class="brand"><div class="brand-mark">轮</div><div><strong>${html(data.project.name)}</strong><span>${html(data.project.tagline)}</span></div></div>
      <nav class="nav"><a href="#overview">总览</a><a href="#holdings">持仓</a><a href="#chart">净值</a><a href="#candidates">ETF池</a><a href="#history">调仓</a><a href="#data">数据</a><a href="/admin">接口配置</a><a href="/change-password">改密</a><a href="/logout">退出</a></nav>
      <div class="top-actions">${actionButton("一键更新", "full")}${pushButton("推送飞书")}<button class="ghost-button detail-trigger" data-detail="dataHealth" id="refreshInfo">生成于 ${html(data.project.generatedAt)}</button></div>
    </header>

    <section class="hero" id="overview">
      <div class="hero-main">
        <p class="eyebrow">ETF Rotation Backtest</p>
        <h1>基金轮动回测与调仓复核</h1>
        <p class="subtitle">这是按你的 ETF 双动量策略结果重做的前端看板：展示回测表现、目标持仓、调仓频率、基金数据质量和雪球调仓计划。</p>
        <div class="badges">
          <span class="badge">区间 ${html(m.start)} 至 ${html(m.end)}</span>
          <span class="badge">平均每周调仓 ${Number(m.avgWeeklyRebalances || 0).toFixed(2)} 次</span>
          <span class="badge">最多一周 ${m.maxWeeklyRebalances} 次</span>
          <span class="badge">基金池覆盖 ${Number(data.dataHealth.freshCoveragePct || 0).toFixed(0)}%</span>
        </div>
      </div>
      <aside class="hero-side">
        <div class="hero-number"><span>总收益</span><strong>${fmtPct(m.totalReturn)}</strong></div>
        <div class="hero-number"><span>年化收益</span><strong>${fmtPct(m.annualReturn)}</strong></div>
        <div class="hero-number"><span>最大回撤</span><strong>${fmtPct(m.maxDrawdown)}</strong></div>
      </aside>
    </section>

    <section class="metric-grid">
      ${metricCard("总收益", fmtPct(m.totalReturn), `初始 ${fmtMoney(m.initialCapital)} → ${fmtMoney(m.finalValue)}`, "metrics")}
      ${metricCard("年化收益", fmtPct(m.annualReturn), `基准年化 ${fmtPct(m.benchmarkAnnual)}`, "metrics")}
      ${metricCard("最大回撤", fmtPct(m.maxDrawdown), `最长回撤 ${m.maxDdDuration} 天`, "metrics")}
      ${metricCard("Sharpe", Number(m.sharpe || 0).toFixed(3), `Sortino ${Number(m.sortino || 0).toFixed(3)}`, "metrics")}
      ${metricCard("胜率", fmtPct(m.winRate), `盈亏比 ${Number(m.profitLossRatio || 0).toFixed(2)}`, "metrics")}
      ${metricCard("调仓频率", `${Number(m.avgWeeklyRebalances || 0).toFixed(2)}次/周`, `调仓日 ${m.rebalanceDays}，交易 ${m.totalTrades}`, "metrics")}
    </section>

    <section class="grid">
      <article class="panel span-8" id="chart">
        <div class="panel-head">
          <div><p class="panel-kicker">Equity Curve</p><h2>策略净值、基准与回撤</h2></div>
          <div class="legend"><span><i class="strategy-dot"></i>策略</span><span><i class="bench-dot"></i>基准</span><span><i class="dd-dot"></i>回撤</span></div>
        </div>
        <canvas id="navChart" height="360"></canvas>
      </article>

      <article class="panel span-4">
        <div class="panel-head"><div><p class="panel-kicker">Market State</p><h2>信号状态</h2></div></div>
        <div class="mini-grid">
          ${mini("信号日", data.signal.signalDate || "-", "signal")}
          ${mini("执行日", data.signal.execDate || "-", "signal")}
          ${mini("综合得分", Number(signal.avgScore || 0).toFixed(3), "signal")}
          ${mini("市场宽度", fmtPct(signal.breadth || 0), "signal")}
          ${mini("进攻预算", fmtPct(signal.attackBudget || 0, 0), "signal")}
          ${mini("调仓信号", signal.rebalanceSignal ? "触发" : "未触发", "signal")}
        </div>
      </article>

      <article class="panel span-6" id="holdings">
        <div class="panel-head"><div><p class="panel-kicker">Target Allocation</p><h2>最新目标持仓</h2></div></div>
        <div class="holding-list">${holdingRows(data.targetHoldings)}</div>
      </article>

      <article class="panel span-6">
        <div class="panel-head"><div><p class="panel-kicker">Actual Backtest Allocation</p><h2>回测当前持仓</h2></div><span class="badge">${html(data.actualHoldings.date)}</span></div>
        <div class="holding-list">${holdingRows(data.actualHoldings.items)}</div>
      </article>

      <article class="panel span-12">
        <div class="panel-head">
          <div>
            <p class="panel-kicker">Position Score & Weight Logic</p>
            <h2>持仓打分与权重说明</h2>
          </div>
          <span class="badge">解释目标持仓权重来源</span>
        </div>
        <div class="explain-grid">${holdingExplanationCards()}</div>
      </article>

      <article class="panel span-7">
        <div class="panel-head"><div><p class="panel-kicker">Xueqiu Plan</p><h2>雪球调仓计划</h2></div><div class="panel-actions"><span class="badge detail-trigger" data-detail="xueqiu">${html(data.xueqiu.portfolioCode || "-")}</span>${actionButton("一键更新计划", "xueqiu")}</div></div>
        <div class="mini-grid">
          ${mini("变更条数", data.xueqiu.changeCount, "xueqiu")}
          ${mini("买入条数", data.xueqiu.buyCount, "xueqiu")}
          ${mini("卖出条数", data.xueqiu.sellCount, "xueqiu")}
          ${mini("执行日", data.xueqiu.execDate || "-", "xueqiu")}
        </div>
        <div class="change-list" style="margin-top:12px">${changeRows(data.xueqiu.changes)}</div>
      </article>

      <article class="panel span-5" id="data">
        <div class="panel-head"><div><p class="panel-kicker">Data Pipeline</p><h2>基金数据质量</h2></div><span class="badge detail-trigger" data-detail="dataHealth">${Number(data.dataHealth.freshCoveragePct || 0).toFixed(0)}%</span></div>
        <div class="source-grid">
          ${mini("成功下载", `${data.dataHealth.successCount}/${data.dataHealth.poolSize}`, "dataSuccess")}
          ${mini("最新数据日", data.dataHealth.referenceLatestDate || "-", "dataLatest")}
          ${Object.entries(data.dataHealth.sourceCounts || {}).map(([key, value]) => mini(key, value, "dataSource")).join("")}
          ${mini("质量提示", `${data.dataHealth.qualityIssueCodes.length} 个`, "dataQuality")}
        </div>
        <div class="tags" style="margin-top:12px">${data.dataHealth.fallbackCodes.slice(0, 12).map((item) => `<span class="tag detail-trigger" data-detail="dataFallback">${html(item.name)} ${html(item.symbol)}</span>`).join("") || `<span class="tag detail-trigger" data-detail="dataFallback">无备用源</span>`}</div>
      </article>

      <article class="panel span-12" id="candidates">
        <div class="panel-head"><div><p class="panel-kicker">ETF Universe</p><h2>ETF候选池观察</h2></div></div>
        <div class="candidate-tools">
          <input id="candidateSearch" placeholder="搜索 ETF 名称或代码，例如 159915" value="${html(candidateQuery)}" />
          <select id="categoryFilter">${categories.map((item) => `<option ${item === categoryFilter ? "selected" : ""}>${html(item)}</option>`).join("")}</select>
        </div>
        <div class="candidate-list">${candidateCards()}</div>
      </article>

      <article class="panel span-7" id="history">
        <div class="panel-head"><div><p class="panel-kicker">Rebalance History</p><h2>目标持仓变化历史</h2></div><span class="badge">${data.history.length} 次变化</span></div>
        <div class="monthly-grid">
          <table>
            <thead><tr><th>日期</th><th>持仓数</th><th>总仓位</th><th>主要持仓</th></tr></thead>
            <tbody>${data.history.slice(-18).reverse().map((item) => {
              const key = `history:${item.date}`;
              detailPayloads[key] = detail("history", `${item.date} 调仓记录`, item);
              return `<tr class="detail-trigger" data-detail="${html(key)}" tabindex="0"><td>${html(item.date)}</td><td>${item.count}</td><td>${fmtPct(item.gross, 0)}</td><td>${item.holdings.slice(0, 5).map((h) => `${html(h.name)} ${fmtPct(h.weight, 0)}`).join(" / ")}</td></tr>`;
            }).join("")}</tbody>
          </table>
        </div>
      </article>

      <article class="panel span-5">
        <div class="panel-head"><div><p class="panel-kicker">Recent Trades</p><h2>最近成交</h2></div></div>
        <div class="trade-list">${tradeRows(data.recentTrades)}</div>
      </article>

      <article class="panel span-12">
        <div class="panel-head"><div><p class="panel-kicker">Monthly Returns</p><h2>月度收益矩阵</h2></div></div>
        <div class="monthly-grid">${monthlyTable()}</div>
      </article>
    </section>
  `;

  document.querySelector("#candidateSearch")?.addEventListener("input", (event) => {
    candidateQuery = event.target.value;
    render();
  });
  document.querySelector("#categoryFilter")?.addEventListener("change", (event) => {
    categoryFilter = event.target.value;
    render();
  });
  document.querySelectorAll("[data-detail]").forEach((node) => {
    const open = () => {
      const item = detailPayloads[node.dataset.detail];
      showModal(item?.title || "明细", renderDetail(item));
    };
    node.addEventListener("click", open);
    node.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        open();
      }
    });
  });
  document.querySelectorAll("[data-update-mode]").forEach((node) => {
    node.addEventListener("click", () => runUpdate(node.dataset.updateMode || "full"));
  });
  document.querySelector("[data-push-feishu]")?.addEventListener("click", pushFeishu);
  drawChart("navChart", [
    { points: data.series, key: "strategy", color: "#137a55", width: 2.8 },
    { points: data.series, key: "benchmark", color: "#c2772a", width: 2.1 },
    { points: data.series, key: "drawdown", color: "#bd4c35", width: 1.7 },
  ]);
}

window.addEventListener("resize", () => drawChart("navChart", [
  { points: data.series, key: "strategy", color: "#137a55", width: 2.8 },
  { points: data.series, key: "benchmark", color: "#c2772a", width: 2.1 },
  { points: data.series, key: "drawdown", color: "#bd4c35", width: 1.7 },
]));

render();
