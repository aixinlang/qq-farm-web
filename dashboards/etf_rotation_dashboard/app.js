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

function stringifyDetail(value) {
  if (Array.isArray(value)) {
    if (!value.length) return "暂无明细";
    return value.map((item, index) => `${index + 1}. ${typeof item === "object" ? JSON.stringify(item, null, 2) : item}`).join("\n\n");
  }
  if (value && typeof value === "object") return JSON.stringify(value, null, 2);
  return String(value ?? "暂无明细");
}

function showModal(title, content) {
  let modal = document.querySelector("#detailModal");
  if (!modal) {
    modal = document.createElement("div");
    modal.id = "detailModal";
    modal.className = "modal-backdrop";
    modal.innerHTML = `
      <div class="modal-panel">
        <div class="modal-head"><h3></h3><button class="modal-close" type="button">关闭</button></div>
        <pre class="modal-body"></pre>
      </div>
    `;
    document.body.appendChild(modal);
    modal.querySelector(".modal-close").addEventListener("click", () => modal.classList.remove("show"));
    modal.addEventListener("click", (event) => {
      if (event.target === modal) modal.classList.remove("show");
    });
  }
  modal.querySelector("h3").textContent = title;
  modal.querySelector(".modal-body").textContent = content;
  modal.classList.add("show");
}

async function runUpdate(mode) {
  const title = mode === "xueqiu" ? "雪球调仓计划更新" : "全局模型更新";
  showModal(title, "正在运行，请不要重复点击。全量更新可能需要几分钟...");
  try {
    const resp = await fetch("/api/admin/run-update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    const result = await resp.json();
    showModal(title, stringifyDetail(result));
    if (result.ok) {
      setTimeout(() => window.location.reload(), 1200);
    }
  } catch (error) {
    showModal(title, `请求失败：${error.message || error}`);
  }
}

async function pushFeishu() {
  const title = "推送飞书";
  showModal(title, "正在整理最新调仓结果并推送到飞书...");
  try {
    const resp = await fetch("/api/admin/push-feishu", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: "网页按钮" }),
    });
    const result = await resp.json();
    showModal(title, stringifyDetail(result));
  } catch (error) {
    showModal(title, `请求失败：${error.message || error}`);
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
    detailPayloads[key] = { title: `${item.name} ${item.symbol}`, value: item };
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
    detailPayloads[key] = { title: `${item.name || item.symbol || "调仓变化"}`, value: item };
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
    detailPayloads[key] = { title: `${item.date} ${item.name}`, value: item };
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
            return `<td class="${cls}">${value === undefined ? "-" : fmtPct(value, 2, true)}</td>`;
          }).join("")}
          <td class="${(data.monthly.annual[year] || 0) >= 0 ? "positive" : "negative"}">${fmtPct(data.monthly.annual[year] || 0, 2, true)}</td>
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
    detailPayloads[key] = { title: `${item.name} ${item.symbol}`, value: item };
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
  return items.map((item) => `
    <article class="explain-card ${Number(item.weight || 0) >= 20 ? "core" : ""}">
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
  `).join("");
}

function render() {
  detailPayloads = {};
  const m = data.metrics;
  const signal = data.signal.state || {};
  const categories = ["全部", "当前持仓", ...new Set(data.candidates.map((item) => item.category))];
  detailPayloads.metrics = { title: "绩效指标明细", value: data.metrics };
  detailPayloads.signal = { title: "信号状态明细", value: data.signal };
  detailPayloads.dataHealth = { title: "基金数据质量总览", value: data.dataHealth };
  detailPayloads.dataSuccess = { title: "数据下载统计", value: { successCount: data.dataHealth.successCount, cachedCount: data.dataHealth.cachedCount, poolSize: data.dataHealth.poolSize, sourceCounts: data.dataHealth.sourceCounts } };
  detailPayloads.dataLatest = { title: "最新数据日期", value: { referenceLatestDate: data.dataHealth.referenceLatestDate, expectedLatestDate: data.dataHealth.expectedLatestDate, runTime: data.dataHealth.runTime } };
  detailPayloads.dataSource = { title: "数据来源统计", value: data.dataHealth.sourceCounts || {} };
  detailPayloads.dataQuality = { title: "质量提示标的", value: data.dataHealth.qualityIssueCodes || [] };
  detailPayloads.dataFallback = { title: "备用源标的", value: data.dataHealth.fallbackCodes || [] };
  detailPayloads.dataFailed = { title: "失败标的", value: data.dataHealth.failedCodes || [] };
  detailPayloads.xueqiu = { title: "雪球调仓计划明细", value: data.xueqiu };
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
            <tbody>${data.history.slice(-18).reverse().map((item) => `<tr><td>${html(item.date)}</td><td>${item.count}</td><td>${fmtPct(item.gross, 0)}</td><td>${item.holdings.slice(0, 5).map((h) => `${html(h.name)} ${fmtPct(h.weight, 0)}`).join(" / ")}</td></tr>`).join("")}</tbody>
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
      showModal(item?.title || "明细", stringifyDetail(item?.value ?? "暂无明细"));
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
