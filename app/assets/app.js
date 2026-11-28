/* DQAgent 现场可交互 dashboard —— 单列大屏流：数仓→检测→归因→整改→审批→可观测。 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function esc(s) {
    if (s === null || s === undefined) return '';
    return String(s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  async function api(path, opts = {}) {
    const r = await fetch(path, {
      method: opts.method || 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
    if (!r.ok) {
      let text = '';
      try { text = await r.text(); } catch (e) { /* ignore */ }
      throw new Error(text || ('HTTP ' + r.status));
    }
    return r.json();
  }

  const state = { runId: null, patrol: null, beat: 0, busy: false, warehouse: null, lastInject: null };

  function setStatus(text, cls) {
    $('status').className = 'status' + (cls ? ' ' + cls : '');
    $('status-text').textContent = text;
  }

  function setBusy(b) {
    state.busy = b;
    ['btn-reset', 'btn-inject', 'btn-trigger'].forEach((id) => { $(id).disabled = b; });
  }

  function updateCost(cost) {
    if (!cost) return;
    $('cost-tokens').textContent = (cost.total_tokens ?? '—').toLocaleString();
    $('cost-cost').textContent = cost.total_cost != null ? '¥' + Number(cost.total_cost).toFixed(4) : '—';
    $('cost-calls').textContent = (cost.llm_calls ?? '—').toLocaleString();
  }

  // ---------- 拍导航 ----------
  function showBeat(n) {
    state.beat = n;
    document.querySelectorAll('.beat').forEach((b, i) => b.classList.toggle('active', i === n));
    $('stage').innerHTML = renderBeat(n);
    if (n === 0) drawDagEdges();  // 血缘图边需等节点渲染后读坐标再画
  }

  function renderBeat(n) {
    if (n === 0) return renderWarehouse();
    if (n === 1) return renderDetection();
    if (n === 2) return renderDiagnosis();
    if (n === 3) return renderRemediation();
    if (n === 4) return renderApproval();
    if (n === 5) return renderRecheck();
    if (n === 6) return renderObservability();
    return '';
  }

  // ---------- ① 数仓全景（layered DAG 血缘图） ----------
  function renderWarehouse() {
    const w = state.warehouse;
    if (!w) {
      return '<div class="empty">数仓概览加载中…</div>';
    }
    const layerOrder = [
      ['ods', 'ODS 贴源层'], ['dwd', 'DWD 明细层'], ['dim', 'DIM 维度层'],
      ['dws', 'DWS 汇总层'], ['ads', 'ADS 应用层'],
    ];
    const rowsByTable = {};
    (w.tables || []).forEach((t) => { rowsByTable[t.name] = t.rows; });
    const anom = anomalyTables();
    const injected = injectedTables();

    let cols = '';
    for (const [key, label] of layerOrder) {
      const tables = (w.layers && w.layers[key]) || [];
      const nodes = tables.map((t) => {
        const rows = rowsByTable[t];
        const hit = (anom.has(t) || injected.has(t)) ? ' dag-node--anomaly' : '';
        return `<div class="dag-node${hit}" data-table="${esc(t)}">
          <span class="dag-node-name">${esc(t)}</span>
          ${rows != null ? `<span class="dag-node-rows">${Number(rows).toLocaleString()}</span>` : ''}
        </div>`;
      }).join('');
      cols += `<div class="dag-layer ${key}">
        <div class="dag-layer-head">${label}<span class="dag-layer-count">${tables.length} 表</span></div>
        <div class="dag-layer-body">${nodes || '<span class="dag-empty">—</span>'}</div>
      </div>`;
    }
    const edgeCount = (w.edges || []).length;
    const injectPanel = state.lastInject && state.lastInject.faults
      ? renderInjectReport(state.lastInject.faults) : '';
    return `<h2 class="section-title">数仓全景</h2>
      <p class="section-sub">五层 ODS→DWD→DIM→DWS→ADS 有向血缘，同层同色；${edgeCount} 条边，异常/注入表标红点。</p>
      ${injectPanel}
      <div class="dag-wrap"><div class="dag" id="dag"><svg class="dag-svg" id="dag-svg"></svg>${cols}</div></div>`;
  }

  const TYPE_CN = {
    duplicate: '主键重复', join_fanout: 'JOIN 膨胀', orphan: '孤儿外键',
    null_rate: '空值率', value_range: '值域异常',
  };

  function renderInjectReport(faults) {
    const rows = faults.map((f) => `<tr>
      <td><span class="badge">${esc(TYPE_CN[f.type] || f.type)}</span></td>
      <td class="mono">${esc(f.table)}</td>
      <td class="mono">${Number(f.rows).toLocaleString()}</td>
      <td>${esc(f.desc)}</td>
    </tr>`).join('');
    return `<div class="panel inject-panel">
      <div class="panel-head">注入报告 · ${faults.length} 类故障</div>
      <div class="panel-body"><table class="cost-table">
        <tr><th>类型</th><th>表</th><th>行数</th><th>说明</th></tr>${rows}</table></div>
    </div>`;
  }

  function anomalyTables() {
    const anoms = patrolState('anomalies');
    if (!anoms || !anoms.length) return new Set();
    return new Set(anoms.map((a) => a.table).filter(Boolean));
  }

  function injectedTables() {
    const faults = state.lastInject && state.lastInject.faults;
    if (!faults || !faults.length) return new Set();
    return new Set(faults.map((f) => f.table).filter(Boolean));
  }

  // 节点渲染完后读 getBoundingClientRect 相对容器坐标，画上游→下游贝塞尔边
  function drawDagEdges() {
    const container = $('dag');
    const svg = $('dag-svg');
    if (!container || !svg || !state.warehouse) return;
    const crect = container.getBoundingClientRect();
    const nodes = {};
    container.querySelectorAll('.dag-node').forEach((el) => { nodes[el.dataset.table] = el.getBoundingClientRect(); });
    let paths = '';
    for (const [p, c] of (state.warehouse.edges || [])) {
      const a = nodes[p]; const b = nodes[c];
      if (!a || !b) continue;
      const x1 = a.right - crect.left;
      const y1 = a.top - crect.top + a.height / 2;
      const x2 = b.left - crect.left;
      const y2 = b.top - crect.top + b.height / 2;
      const dx = Math.max(24, (x2 - x1) * 0.5);
      paths += `<path d="M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}" />`;
    }
    svg.innerHTML = paths;
  }

  // 各拍叙事头：大字结论（数字高亮）+ 一句话叙事
  function narrative(bigHtml, line) {
    return `<div class="narrative">
      <div class="narrative-big">${bigHtml}</div>
      <div class="narrative-line">${esc(line)}</div>
    </div>`;
  }

  // ---------- ② 检测 ----------
  function renderDetection() {
    const anomalies = patrolState('anomalies');
    if (anomalies === null) {
      return '<div class="empty">尚未巡检。点「触发巡检」开始。</div>';
    }
    const count = (l) => anomalies.filter((a) => a.layer === l).length;
    if (anomalies.length === 0) {
      return `<h2 class="section-title">检测</h2>
        ${narrative('检出 <span class="narrative-num">0</span> 条异常', '数仓干净 —— 注入故障前无异常。')}
        <div class="empty">无异常。</div>`;
    }
    const l0 = count('l0'), l1 = count('l1'), l2 = count('l2');
    const funnel = `<div class="funnel">
      <div class="funnel-stage"><div class="fs-label">L0 规则</div><div class="fs-count">${l0}</div></div>
      <div class="funnel-stage"><div class="fs-label">L1 统计</div><div class="fs-count">${l1}</div></div>
      <div class="funnel-stage"><div class="fs-label">L2 语义</div><div class="fs-count">${l2}</div></div>
    </div>`;
    const cards = anomalies.map(anomalyCard).join('');
    return `<h2 class="section-title">检测</h2>
      ${narrative(`检出 <span class="narrative-num">${anomalies.length}</span> 条异常`,
        `L0 规则 ${l0} · L1 统计 ${l1} · L2 语义 ${l2} —— 先确定性兜底，抓不到再统计，最后才问 LLM`)}
      ${funnel}${cards}`;
  }

  function anomalyCard(a) {
    const sev = a.severity || 'medium';
    const ev = a.evidence || {};
    const rowKeys = ev.rows && ev.rows.length ? Object.keys(ev.rows[0]) : [];
    const rowsHtml = ev.rows && ev.rows.length
      ? `<table class="rows-table"><tr>${rowKeys.map((k) => `<th>${esc(k)}</th>`).join('')}</tr>` +
        ev.rows.map((r) => `<tr>${rowKeys.map((k) => `<td>${esc(r[k])}</td>`).join('')}</tr>`).join('') + '</table>'
      : '';
    const lineage = ev.lineage && ev.lineage.length ? esc(ev.lineage.join(' → ')) : '';
    const blast = ev.blast_radius && ev.blast_radius.length ? esc(ev.blast_radius.join(' → ')) : '';
    return `<div class="anomaly-card" onclick="this.classList.toggle('open')">
      <div class="anomaly-head">
        <span class="sev-dot ${sev}"></span>
        <span class="type">${esc(a.type)}</span>
        <span class="target">${esc(a.table)}${a.column ? '.' + esc(a.column) : ''}</span>
        <span class="badge ${sev}">${sev}</span>
        <span class="chev">▾</span>
      </div>
      <div class="evidence">
        ${ev.query ? `<div class="ev-label">SQL</div><div class="sql-block">${esc(ev.query)}</div>` : ''}
        ${ev.actual ? `<div class="ev-label">实际</div><div class="actual">${esc(ev.actual)}</div>` : ''}
        ${ev.expected ? `<div class="ev-label">期望</div><div class="expected">${esc(ev.expected)}</div>` : ''}
        ${rowsHtml ? `<div class="ev-label">命中行</div>${rowsHtml}` : ''}
        ${lineage ? `<div class="ev-label">上游血缘</div><div class="mono">${lineage}</div>` : ''}
        ${blast ? `<div class="ev-label">影响面</div><div class="mono">${blast}</div>` : ''}
      </div>
    </div>`;
  }

  // ---------- ③ 归因 ----------
  function renderDiagnosis() {
    const diags = patrolState('diagnoses') || [];
    if (!diags.length) {
      return '<h2 class="section-title">归因</h2><div class="empty">尚无归因结果。</div>';
    }
    const anomalies = patrolState('anomalies') || [];
    const cards = diags.map((d, i) => {
      const chain = (d.evidence_chain || []).length;
      const cases = (d.matched_cases || []).length;
      const a = anomalies[i];
      const tag = a ? `<span class="diag-anomaly">对应 ${esc(a.type)} · ${esc(a.table)}</span>` : '';
      return `<div class="diag-card"><div class="diag-head">
        <span class="diag-cat">${esc(d.root_cause_category)}</span>
        <span class="diag-conf">${(Number(d.confidence) * 100).toFixed(0)}%</span>
        <span class="diag-meta">证据链 ${chain} 条 · 命中案例 ${cases} 个</span>
        ${tag}
      </div></div>`;
    }).join('');
    return `<h2 class="section-title">归因</h2>
      ${narrative(`<span class="narrative-num">${diags.length}</span> 条异常已定位根因`,
        '确定性取证（血缘/表结构/相似案例）+ 单次 LLM 判定，每条带置信度')}
      ${cards}`;
  }

  // ---------- ④ 整改 ----------
  function renderRemediation() {
    const rems = patrolState('remediations') || [];
    if (!rems.length) {
      return '<h2 class="section-title">整改</h2><div class="empty">尚无整改方案。</div>';
    }
    const anomalies = patrolState('anomalies') || [];
    const high = rems.filter((r) => r.risk_level === 'high').length;
    const cards = rems.map((r, i) => {
      const a = anomalies[i];
      const tag = a ? `<span class="remed-anomaly">对应 ${esc(a.type)} · ${esc(a.table)}</span>` : '';
      return `<div class="remed-card">
        <div class="remed-head">
          <span class="action">${esc(r.action_type)}</span>
          <span class="badge ${r.risk_level}">${r.risk_level}</span>
          ${tag}
        </div>
        ${r.sql_or_suggestion ? `<div class="remed-sql">${esc(r.sql_or_suggestion)}</div>` : ''}
      </div>`;
    }).join('');
    return `<h2 class="section-title">整改</h2>
      ${narrative(`<span class="narrative-num">${rems.length}</span> 条方案 · <span class="narrative-num">${high}</span> 条高危需审批`,
        '能确定性修的给 SQL，真相丢失的开工单，高危一律人工审批')}
      ${cards}`;
  }

  // ---------- ⑤ 审批 ----------
  function renderApproval() {
    const rems = patrolState('remediations') || [];
    const highRisk = rems.filter((r) => r.risk_level === 'high');
    const status = state.patrol ? state.patrol.status : '';
    if (status === 'awaiting_approval' && highRisk.length) {
      const cards = highRisk.map((r) => `<div class="approval-card">
        <div class="mono" style="font-weight:600">${esc(r.action_type)}</div>
        <div style="margin-top:.3rem;font-family:var(--mono);font-size:.78rem;white-space:pre-wrap">${esc(r.sql_or_suggestion || '')}</div>
      </div>`).join('');
      return `<h2 class="section-title">审批</h2>
        ${narrative(`<span class="narrative-num">${highRisk.length}</span> 条高危整改`,
          'Agent 没有写库能力，高危修复只提案不执行，由你拍板')}
        ${cards}
        <div class="approval-actions">
          <button class="btn approve" onclick="window.dqApprove('approved')">批准全部</button>
          <button class="btn reject" onclick="window.dqApprove('rejected')">拒绝全部</button>
        </div>`;
    }
    return '<h2 class="section-title">审批</h2><div class="empty">无待审批项（低危/无高危自动完成，或已审批）。</div>';
  }

  // ---------- ⑥ 复检（沙箱复检：修复方案在隔离沙箱执行 + 重跑检测验证） ----------
  function renderRecheck() {
    const rechecks = patrolState('rechecks');
    if (rechecks === null) {
      return '<h2 class="section-title">复检</h2><div class="empty">尚未巡检。点「触发巡检」开始。</div>';
    }
    if (!rechecks.length) {
      return '<h2 class="section-title">复检</h2><div class="empty">无异常，无需复检。</div>';
    }
    const REV_CN = {
      reversible: '可回滚', reversible_side_effect: '可回滚·有副作用',
      irreversible: '不可逆', unknown: '未知',
    };
    const rows = rechecks.map((r) => {
      let cls, txt;
      if (r.resolved) { cls = 'recheck-ok'; txt = '已消除'; }
      else if (r.layer === 'l2') { cls = 'recheck-skip'; txt = '不可自动验证'; }
      else if (r.action === 'ticket') { cls = 'recheck-skip'; txt = '需上游重跑'; }
      else { cls = 'recheck-fail'; txt = '未消除'; }
      return `<tr>
        <td class="mono">${esc(r.anomaly_type)} · ${esc(r.table)}${r.column ? '.' + esc(r.column) : ''}</td>
        <td class="mono">${esc(r.action)}</td>
        <td>${REV_CN[r.reversibility] || esc(r.reversibility)}</td>
        <td class="mono">${r.applied ? '✓' : '—'}</td>
        <td class="${cls}">${txt}</td>
      </tr>`;
    }).join('');
    const nResolved = rechecks.filter((r) => r.resolved).length;
    const nTicket = rechecks.filter((r) => r.action === 'ticket').length;
    return `<h2 class="section-title">复检</h2>
      ${narrative(`<span class="narrative-num">${nResolved}</span> 条已消除 · <span class="narrative-num">${nTicket}</span> 条需上游重跑`,
        '修复方案先在隔离沙箱执行、重跑检测验证：可回滚的自动修好，数据丢失类的开 ticket 等上游重跑，不碰生产库。')}
      <div class="panel"><div class="panel-head">沙箱复检结果</div>
        <div class="panel-body"><table class="cost-table">
          <tr><th>异常</th><th>方案</th><th>可回滚性</th><th>执行</th><th>结果</th></tr>${rows}
        </table></div></div>`;
  }

  // ---------- ⑦ 可观测 ----------
  const STEP_NAMES = {
    'node:inspect': '检测', 'node:diagnose': '归因', 'node:remediate': '整改',
    'node:approve': '审批', 'node:report': '报告',
  };
  const STEP_NOTES = {
    'node:inspect': '确定性规则 + 统计，不调 LLM',
    'node:diagnose': '确定性取证 + 1 次 LLM 判定根因',
    'node:remediate': 'LLM 生成修复方案（能确定性修的给 SQL）',
    'node:approve': '人工拍板，不花钱',
    'node:report': 'LLM 汇总巡检结论',
  };

  // 归集 span 子树：把根节点下 llm 子 span 的 token/成本/调用次数加起来（trace 树，非 by_name 平铺）
  function subtreeSum(span, pick) {
    let v = pick(span);
    for (const c of span.children || []) v += subtreeSum(c, pick);
    return v;
  }

  // 巡检报告（报告 Agent 的最终结论）：可点击展开，结构化中文，非英文 dump
  function renderReport() {
    const s = state.patrol && state.patrol.state;
    const report = (s && s.report) || null;
    if (!report) {
      return '<div class="panel"><div class="panel-body obs-note">巡检报告：审批通过后由报告 Agent 生成。</div></div>';
    }
    const anomalies = (s && s.anomalies) || [];
    const diagnoses = (s && s.diagnoses) || [];
    const remediations = (s && s.remediations) || [];
    const cost = state.patrol.cost || {};
    const layerCount = (l) => anomalies.filter((a) => a.layer === l).length;
    const nHigh = remediations.filter((r) => r.risk_level === 'high').length;
    const confAvg = diagnoses.length
      ? Math.round(diagnoses.reduce((t, d) => t + (Number(d.confidence) || 0), 0) / diagnoses.length * 100)
      : 0;
    const item = (k, v, sub) => `<div class="report-item"><span class="ri-k">${k}</span><span class="ri-v">${v}</span><span class="ri-sub">${sub}</span></div>`;

    return `<div class="report-card" onclick="this.classList.toggle('open')">
      <div class="report-head">
        <span class="report-title">巡检报告</span>
        <span class="report-meta">${anomalies.length} 条异常 · ${remediations.length} 条整改</span>
        <span class="chev">▾</span>
      </div>
      <div class="report-body">
        <div class="report-grid">
          ${item('检出', `${anomalies.length} 条异常`, `L0 ${layerCount('l0')} · L1 ${layerCount('l1')} · L2 ${layerCount('l2')}`)}
          ${item('归因', `${diagnoses.length} 条已定位`, diagnoses.length ? `平均置信度 ${confAvg}%` : '—')}
          ${item('整改', `${remediations.length} 条方案`, `${nHigh} 条高危需审批`)}
          ${item('成本', `¥${Number(cost.total_cost || 0).toFixed(4)}`, `${(cost.total_tokens || 0).toLocaleString()} token · ${cost.llm_calls || 0} 次调用`)}
        </div>
        <div class="report-conclusion">${esc(report.summary || '')}</div>
      </div>
    </div>`;
  }

  function renderObservability() {
    if (!state.patrol) {
      return '<h2 class="section-title">可观测</h2><div class="empty">尚无巡检数据。</div>';
    }
    const trace = state.patrol.trace || [];
    const cost = state.patrol.cost || {};
    const totalTokens = cost.total_tokens || 0;
    const totalCost = cost.total_cost || 0;
    const llmCalls = cost.llm_calls || 0;

    // 按步骤名聚合：approve 节点 interrupt + resume 各产一个 root span，合并成一行「审批」
    const steps = [];
    const byName = {};
    for (const root of trace) {
      let s = byName[root.name];
      if (!s) {
        s = {
          label: STEP_NAMES[root.name] || root.name.replace(/^node:/, ''),
          note: STEP_NOTES[root.name] || '',
          duration: 0, tokens: 0, cost: 0,
        };
        byName[root.name] = s;
        steps.push(s);
      }
      s.duration += root.duration || 0;
      s.tokens += subtreeSum(root, (x) => x.tokens || 0);
      s.cost += subtreeSum(root, (x) => x.cost || 0);
    }
    const totalDur = steps.reduce((s, x) => s + x.duration, 0);
    const maxTokens = steps.reduce((m, x) => Math.max(m, x.tokens), 1);

    const stepRows = steps.map((s) => `
      <tr>
        <td class="obs-step">${esc(s.label)}</td>
        <td class="mono">${(s.duration * 1000).toFixed(0)} ms</td>
        <td><div class="obs-token"><span class="mono">${s.tokens.toLocaleString()}</span>
          <div class="obs-bar"><div class="obs-bar-fill" style="width:${Math.round(s.tokens / maxTokens * 100)}%"></div></div></div></td>
        <td class="mono">¥${Number(s.cost).toFixed(4)}</td>
        <td class="obs-note">${esc(s.note)}</td>
      </tr>`).join('');

    return `<h2 class="section-title">可观测</h2>
      ${renderReport()}
      ${narrative(`本次巡检 <span class="narrative-num">${llmCalls}</span> 次 LLM 调用 · <span class="narrative-num">${totalTokens.toLocaleString()}</span> token · <span class="narrative-num">¥${Number(totalCost).toFixed(4)}</span>`,
        '钱只花在归因/整改/报告的 LLM 调用；检测是确定性规则、审批是人工，都不花 token。')}
      <div class="big-costs">
        <div class="big-cost"><div class="k">总耗时</div><div class="v">${(totalDur * 1000).toFixed(0)} ms</div></div>
        <div class="big-cost"><div class="k">LLM 调用</div><div class="v">${llmCalls} 次</div></div>
        <div class="big-cost"><div class="k">总 token</div><div class="v">${totalTokens.toLocaleString()}</div></div>
        <div class="big-cost"><div class="k">总成本</div><div class="v">¥${Number(totalCost).toFixed(4)}</div></div>
      </div>
      <div class="panel"><div class="panel-head">钱和时间花在哪一步</div>
        <div class="panel-body"><table class="cost-table obs-table">
          <tr><th>步骤</th><th>耗时</th><th>token（花在哪）</th><th>成本</th><th>这步做什么</th></tr>
          ${stepRows || '<tr><td colspan="5" class="obs-note">无观测数据（未开启 tracer）。</td></tr>'}
        </table></div></div>`;
  }

  function patrolState(key) {
    if (!state.patrol || !state.patrol.state) return null;
    return state.patrol.state[key];
  }

  // ---------- 交互 ----------
  async function loadWarehouse() {
    try {
      state.warehouse = await api('/warehouse');
    } catch (e) {
      state.warehouse = null;
    }
    showBeat(state.beat);
  }

  async function loadHealth() {
    try {
      const h = await api('/health');
      if (h.llm_configured === false) {
        $('stage').innerHTML = '<div class="error-box">未配置 DEEPSEEK_API_KEY：检测层（L0/L1）可离线运行，但归因/整改/报告需 key。请在后端 .env 配置后重启。</div>';
      }
    } catch (e) { /* ignore */ }
  }

  async function reset() {
    setBusy(true);
    setStatus('重置中…', 'running');
    try {
      await api('/demo/reset', { method: 'POST' });
      state.patrol = null;
      state.lastInject = null;
      await loadWarehouse();
      setStatus('已重置（干净）', 'completed');
    } catch (e) {
      setStatus('重置失败', 'error');
    } finally {
      setBusy(false);
    }
  }

  async function inject() {
    setBusy(true);
    setStatus('注入中…', 'running');
    try {
      await api('/demo/reset', { method: 'POST' });   // 先重置再注入：幂等，连续点不产生双份
      const r = await api('/demo/inject', { method: 'POST' });
      state.lastInject = r;
      state.patrol = null;
      await loadWarehouse();
      const n = r.faults ? r.faults.length : r.injected;
      setStatus('已注入 ' + n + ' 类故障', 'completed');
    } catch (e) {
      setStatus('注入失败', 'error');
    } finally {
      setBusy(false);
    }
  }

  async function triggerPatrol() {
    setBusy(true);
    setStatus('触发中…', 'running');
    try {
      const r = await api('/patrol', { method: 'POST' });
      state.runId = r.run_id;
      await pollPatrol(r.run_id);
    } catch (e) {
      setStatus('触发失败', 'error');
      $('stage').innerHTML = `<div class="error-box">触发巡检失败：${esc(e.message)}。检查后端日志 / 是否配置 DEEPSEEK_API_KEY。</div>`;
    } finally {
      setBusy(false);
    }
  }

  async function pollPatrol(runId) {
    const deadline = Date.now() + 300000; // 5 分钟超时
    let runningShown = false;
    while (Date.now() < deadline) {
      const d = await api('/patrol/' + runId);
      if (d.status === 'running') {
        setStatus('巡检中…', 'running');
        if (!runningShown) {
          $('stage').innerHTML = '<div class="empty">巡检进行中…（检测 → 归因 → 整改 → 审批）</div>';
          runningShown = true;
        }
        await sleep(800);
        continue;
      }
      state.patrol = d;
      updateCost(d.cost);
      if (d.status === 'failed') {
        setStatus('失败', 'error');
        $('stage').innerHTML = '<div class="error-box">巡检失败：' + esc(d.error || '未知错误') + '。检查 DEEPSEEK_API_KEY + 网络。</div>';
        return;
      }
      if (d.status === 'awaiting_approval') {
        setStatus('待审批', 'awaiting');
        showBeat(4);
      } else {
        setStatus('完成', 'completed');
        showBeat(5);
      }
      return;
    }
    setStatus('巡检超时', 'error');
    $('stage').innerHTML = '<div class="error-box">巡检超时：LLM 调用可能失败（检查是否配置 DEEPSEEK_API_KEY + 网络）。</div>';
  }

  async function approveAll(decision) {
    const rems = patrolState('remediations') || [];
    const highRisk = rems.filter((r) => r.risk_level === 'high');
    const decisionObj = {};
    highRisk.forEach((_, i) => { decisionObj[i] = decision; });
    setStatus('审批中…', 'running');
    try {
      await api('/patrol/' + state.runId + '/approve', { method: 'POST', body: { decision: decisionObj } });
      const d = await api('/patrol/' + state.runId);
      state.patrol = d;
      updateCost(d.cost);
      setStatus('完成', 'completed');
      showBeat(5);
    } catch (e) {
      setStatus('审批失败', 'error');
    }
  }

  // 暴露给 inline onclick
  window.dqApprove = approveAll;

  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('.beat').forEach((b) => {
      b.addEventListener('click', () => showBeat(Number(b.dataset.beat)));
    });
    $('btn-reset').addEventListener('click', reset);
    $('btn-inject').addEventListener('click', inject);
    $('btn-trigger').addEventListener('click', triggerPatrol);
    showBeat(0);
    loadWarehouse();
    loadHealth();
  });
})();
