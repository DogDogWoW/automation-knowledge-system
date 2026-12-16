"use strict";

const pages = {
  overview: ["概览", "知识包、索引与会话状态"],
  packages: ["知识包", "查看技术知识与游戏领域知识的发布版本"],
  explorer: ["知识检索", "按任务关键词和目标版本查找规则"],
  activation: ["激活中心", "检查必需知识、依赖路径和 Token 预算"],
  sessions: ["上下文会话", "查看本次任务的已激活知识和变更记录"],
  sources: ["来源与版本", "核对 Git 来源、文件位置和知识修订"],
  governance: ["验证与审核", "跟踪候选知识、复验及变更状态"],
  index: ["索引与健康", "查看索引代次及本机服务任务"],
};
const labels = {
  ready: "就绪", empty: "尚未构建", created: "已创建", active: "活动中", closed: "已关闭",
  activated: "已激活", already_active: "已激活", deferred: "暂缓", rejected: "拒绝",
  excluded: "已排除", unresolved: "未解决", mandatory: "必需", recommended: "推荐",
  conditional: "有条件", framework: "框架", driver: "驱动", game: "游戏", verified: "已验证",
  pending: "待处理", draft: "草稿", published: "已发布", failed: "失败", succeeded: "成功",
  approved: "已批准", validated: "已校验", in_review: "审核中", validation_failed: "校验失败",
  candidate: "候选", conflict: "证据冲突", needs_review: "待审核", record_usage: "记录实际用量",
  needs_more_evidence: "待补证据", withdrawn: "已撤回",
  passed: "通过", indexed: "已入索引", imported: "已导入", index_failed: "索引失败", not_indexed: "未入索引",
  queued: "排队中", running: "执行中", summary: "摘要", operational: "操作", detailed: "详细",
  source: "原文", create: "创建", close: "关闭", expand: "扩展", refresh: "刷新版本",
  deactivate: "停用", rebuild: "重建", publish_snapshot: "发布快照", read_snapshot: "读取快照",
  revoke_snapshot: "撤回快照", independent_review_required: "请使用独立审核主体作出决定",
  source_conflict: "外部提交与权威版本有重叠改动",
  knowledge_unavailable: "知识不可用", budget_insufficient: "预算不足",
  explicitly_excluded: "显式排除", explicit_knowledge: "显式指定", lexical_match: "检索匹配",
  required_knowledge: "任务必需",
  domain_background: "任务领域背景",
  matched_trigger: "满足触发条件", required_dependency: "依赖条目",
  unresolved_conflict: "存在冲突", dependency_cycle: "循环依赖",
  invalid_token: "凭证不可用", forbidden: "当前凭证无权访问", revision_conflict: "会话已更新，请重新读取",
  unresolved_activation: "必需知识无法激活", index_unavailable: "索引尚未就绪",
  exact_id: "精确 ID", exact_alias: "精确别名", lexical: "全文匹配", browse: "浏览",
};
const workspace = document.querySelector("#workspace");
const status = document.querySelector("#status");
const connection = document.querySelector("#connection");
const connect = document.querySelector("#connect");
const tokenInput = document.querySelector("#credential");
const disconnect = document.querySelector("#disconnect");
let credential = "";
let project = "";
let generation = 0;

function showStatus(message, error = false) {
  status.textContent = message;
  status.toggleAttribute("data-error", error);
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function raw(value, label = "查看结构化数据") {
  const details = element("details");
  details.append(element("summary", label), element("pre", JSON.stringify(value, null, 2)));
  return details;
}

function translate(value) {
  return Object.hasOwn(labels, value) ? labels[value] : value;
}

function pathId(value) {
  if (!/^[A-Za-z0-9][A-Za-z0-9_.:-]*$/.test(value)) throw new Error("请输入有效的 ID 或版本。");
  return encodeURIComponent(value);
}

function splitIds(value) {
  return [...new Set((value || "").split(/[,，\s]+/).filter(Boolean))];
}

async function api(path, params, withProject = false, method = params ? "POST" : "GET") {
  if (!credential) throw new Error("请先连接本机服务。");
  const requestGeneration = generation;
  const url = new URL("/api/v1/" + path, location.origin);
  if (withProject && project && !params) url.searchParams.set("project_id", project);
  const headers = {Authorization: "Bearer " + credential, Accept: "application/json"};
  const options = {headers, method, cache: "no-store", redirect: "error"};
  if (params) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify({schema_version: "1.0", ...params, ...(withProject && project ? {project_id: project} : {})});
  }
  const response = await fetch(url, options);
  const payload = await response.json();
  if (requestGeneration !== generation) throw new Error("连接已变化，请重新请求。");
  if (!response.ok || payload.error) {
    const fault = payload.error || {};
    const error = new Error(translate(fault.code) === fault.code ? fault.message || "请求失败" : translate(fault.code));
    error.details = fault.details;
    throw error;
  }
  return payload.result;
}

function recordButton(label, page, form, values, submit) {
  const button = element("button", label, "secondary");
  button.type = "button";
  button.addEventListener("click", () => {
    if (location.hash !== "#" + page) {
      history.pushState(null, "", "#" + page);
      showPage();
    }
    const target = workspace.querySelector(`form[data-form="${form}"]`);
    for (const [key, value] of Object.entries(values)) target.elements[key].value = value;
    target.scrollIntoView({block: "nearest"});
    if (submit) target.requestSubmit(target.querySelector(`button[value="${submit}"]`));
  });
  return button;
}

function reviewButton(category, id, label = "打开记录") {
  return recordButton(label, "governance", "review", {category, id}, "read");
}

function renderList(output, items) {
  if (!items.length) {
    output.append(element("p", "没有符合条件的记录。", "meta"));
    return;
  }
  const list = element("ul", undefined, "items");
  for (const item of items) {
    const row = element("li");
    row.append(element("h3", item.title || item.name || item.knowledge_id || translate(item.event_type) || item.session_id ||
      item.path || item.id || item.change_set_id || item.candidate_id || translate(item.operation) || "记录"));
    const meta = [item.knowledge_id, item.version || item.package_version, translate(item.kind || item.status),
      translate(item.decision), translate(item.priority), translate(item.projection), translate(item.match),
      item.requested_projection && item.requested_projection !== item.projection && "请求投影 " + translate(item.requested_projection),
      translate(item.index_status),
      item.context_revision !== undefined && "上下文修订 " + item.context_revision,
      item.knowledge_revision !== undefined && "知识修订 " + item.knowledge_revision,
      item.unit_count !== undefined && item.unit_count + " 个知识单元", item.revision !== undefined ?
        "修订 " + item.revision : undefined, item.estimated_tokens !== undefined ? item.estimated_tokens + " Token" :
      undefined, item.task_id, item.repository, item.commit, item.record_id, item.principal_id, item.created_at].filter(Boolean);
    if (meta.length) row.append(element("p", meta.join(" · "), "meta"));
    if (item.summary || item.snippet) row.append(element("p", item.snippet || item.summary));
    if (item.description || item.url || item.content_hash) {
      row.append(element("p", [item.type, item.description, item.url, item.content_hash].filter(Boolean).join(" · "), "meta"));
    }
    if (item.reason) row.append(element("p", translate(item.reason)));
    if (item.dependency_path?.length > 1) row.append(element("p", item.dependency_path.join(" → "), "meta"));
    for (const source of item.source_commits || []) {
      row.append(element("p", source.repository + " · " + source.commit, "meta"));
    }
    if (item.source && !(item.source_commits || []).some(ref => ref.commit === item.source.commit &&
                                                          ref.repository === item.source.repository)) {
      row.append(element("p", item.source.repository + " · " + item.source.commit, "meta"));
    }
    if (item.publication) {
      row.append(element("p", ["Git 已发布", item.publication.published_at, item.publication.commit].filter(Boolean)
        .join(" · "), "meta"));
    }
    if (item.candidate_id && item.artifact_refs) row.append(reviewButton("candidates", item.candidate_id, "打开候选"));
    else if (item.change_set_id) row.append(reviewButton("change-sets", item.change_set_id, "打开变更"));
    else if (item.revalidation_id) row.append(recordButton("打开复验", "governance", "revalidate",
      {id: item.revalidation_id}, "read"));
    else if (item.session_id && !item.event_type) row.append(recordButton("打开会话", "sessions", "session",
      {id: item.session_id}, "status"));
    else if (item.knowledge_id) row.append(recordButton("查看知识", "explorer", "unit", {id: item.knowledge_id}, "unit"));
    else if (item.id && item.index_status) row.append(recordButton("选择版本", "packages", "package-version",
      {id: item.id, version: item.version}));
    row.append(raw(item));
    list.append(row);
  }
  output.append(list);
}

function render(output, data) {
  output.replaceChildren();
  const items = data.items || data.knowledge_references;
  if (data.session_id || data.generation || data.token_usage) {
    const usage = data.token_usage;
    const context = [data.session_id && "会话 " + data.session_id,
      data.context_revision !== undefined && "上下文修订 " + data.context_revision,
      data.generation && "索引代次 " + data.generation,
      usage && "估计 " + usage.estimated + " / " + usage.budget + " Token",
      usage?.actual !== undefined && "实际 " + usage.actual + " Token"].filter(Boolean);
    output.append(element("p", context.join(" · "), "meta"));
    if (usage) output.append(element("p", "估算后剩余 " + Math.max(0, usage.budget - usage.estimated) + " Token", "meta"));
  }
  if (data.new_revision_available) output.append(element("p", "已有新版知识，刷新后可应用到本会话。"));
  if (data.summary && data.session_id) output.append(element("p", data.summary));
  if (data.metrics) renderMetrics(output, data.metrics);
  if (data.jobs) {
    output.append(element("p", "待处理索引任务 " + data.jobs.pending, "meta"));
    for (const [operation, job] of Object.entries(data.jobs.latest)) {
      output.append(recordButton(translate(operation) + " · " + translate(job.status), "index", "job",
        {id: job.job_id}, "lookup"));
    }
  }
  if (items) renderList(output, items);
  const dependencyPaths = (items || []).map(item => item.dependency_path).filter(path => path?.length > 1);
  if (data.id && data.relations) {
    for (const id of data.relations.depends_on || []) dependencyPaths.push([data.id, id]);
  }
  if (dependencyPaths.length) renderDependencies(output, dependencyPaths);
  if (data.unresolved?.length) renderList(output, data.unresolved.map(entry => ({...entry, reason: entry.code})));
  if (data.title && !items) {
    output.append(element("h3", data.title));
    const state = [translate(data.status), translate(data.index_status), data.review?.actor, data.review?.at].filter(Boolean);
    if (state.length) output.append(element("p", state.join(" · "), "meta"));
    if (data.review?.reason) output.append(element("p", data.review.reason));
    if (data.summary) output.append(element("p", data.summary));
    const content = data.body || data.content?.data;
    if (typeof content === "string") output.append(element("pre", content));
    if (data.asset_path && data.governance) {
      const title = "修订 " + data.id;
      if (data.content?.format === "markdown" && data.content.path) {
        output.append(recordButton("编辑 Markdown 草稿", "governance", "change-draft", {
          title, draft_path: data.content.path, draft_kind: "markdown", draft_operation: "update", draft_content: data.body,
        }));
      }
      const definition = {...data, revision: data.revision + 1};
      for (const key of ["asset_path", "body", "package_id", "package_version", "package_compatibility", "projection_text"]) {
        delete definition[key];
      }
      output.append(recordButton("编辑结构化草稿", "governance", "change-draft", {
        title, draft_path: data.asset_path, draft_kind: "unit", draft_operation: "update",
        draft_content: JSON.stringify(definition, null, 2),
      }));
    }
  }
  if (data.diff?.length) {
    output.append(element("h3", "文件差异"));
    for (const file of data.diff) output.append(element("h4", file.path), element("pre", file.text));
  }
  if (data.publish?.resulting_commit || data.release?.resulting_commit) {
    const release = data.publish || data.release;
    output.append(element("p", "Git 发布 " + release.package_version + " · " + release.resulting_commit, "meta"));
  }
  if (data.status === "needs_review" && data.candidate_id && !data.change_set_id) {
    output.append(recordButton("由此候选建立草稿", "governance", "change-draft",
      {candidate_id: data.candidate_id, title: data.title}));
  }
  if (data.candidate_id && data.changes) {
    output.append(reviewButton("candidates", data.candidate_id, "查看关联候选"));
  }
  if (data.change_set_id && data.artifact_refs) {
    output.append(reviewButton("change-sets", data.change_set_id, "查看关联变更"));
  }
  for (const key of data.candidate_ids || []) output.append(reviewButton("candidates", key, "查看采集候选"));
  for (const key of data.evidence_refs || data.evidence_references || []) {
    output.append(reviewButton("evidence", key, "查看证据 " + key.slice(0, 8)));
  }
  for (const key of data.artifact_refs || []) output.append(reviewButton("artifacts", key, "查看来源 " + key.slice(0, 8)));
  if (data.artifact_id && data.excerpt) {
    output.append(reviewButton("artifacts", data.artifact_id, "查看原始来源"), element("pre", data.excerpt));
  }
  if (data.revalidation_runs?.length) renderList(output, data.revalidation_runs);
  if (data.revalidation_id) {
    output.append(element("h3", "复验" + translate(data.status)));
    if (data.requested_knowledge_ids?.length) {
      output.append(element("p", "复验对象 " + data.requested_knowledge_ids.join("、"), "meta"));
    }
    for (const check of data.validation?.checks || []) {
      const checks = {evidence_integrity: "证据完整性", evidence_contains: "证据内容", test_passed: "测试回执"};
      output.append(element("p", (checks[check.kind] || check.kind) + " · " + (check.passed ? "通过" : "失败"), "meta"));
    }
    for (const key of data.validation?.artifact_refs || []) {
      output.append(reviewButton("artifacts", key, "查看复验产物 " + key.slice(0, 8)));
    }
  }
  if (data.analysis?.affected?.length) renderList(output, data.analysis.affected);
  if (data.packages && data.git_commit) {
    output.append(element("p", "扫描提交 " + data.git_commit, "meta"),
      element("p", "权威基线 " + data.authority_commit, "meta"));
    for (const item of data.packages.filter(item => item.valid && item.change === "modified")) {
      output.append(recordButton("为 " + item.path + " 建立外部提交草稿", "governance", "change-draft",
        {package_path: item.path, source_commit: data.git_commit}));
    }
  }
  output.append(raw(data, items || data.title ? "查看完整响应" : "查看结果"));
  if (!items && !data.title) output.lastElementChild.open = true;
}

function renderDependencies(output, paths) {
  const root = new Map();
  for (const path of paths) {
    let branch = root;
    for (const id of path) {
      if (!branch.has(id)) branch.set(id, new Map());
      branch = branch.get(id);
    }
  }
  function nodes(branch) {
    const list = element("ul");
    for (const [id, children] of branch) {
      const node = element("li", id);
      if (children.size) node.append(nodes(children));
      list.append(node);
    }
    return list;
  }
  const section = element("section", undefined, "dependencies");
  section.append(element("h3", "知识依赖图"), nodes(root));
  output.append(section);
}

function renderMetrics(output, metrics) {
  const names = {
    package_scan: "扫描包", index_build: "构建索引", exact_lookup: "精确查询", fts_query: "全文查询",
    dependency_expansion: "展开依赖", activation_plan: "规划激活", context_assembly: "装配上下文",
    estimated_tokens: "累计估算 Token", actual_tokens: "累计实际 Token", dynamic_activations: "动态扩展",
    missing_dependencies: "缺失依赖", conflicts: "冲突",
  };
  const list = element("dl");
  for (const [key, entry] of Object.entries(metrics.timings)) {
    const timing = entry.count ? entry.last_ms.toFixed(2) + " ms（最近），" + entry.count + " 次" : "未测量";
    list.append(element("dt", names[key] || key), element("dd", timing));
  }
  for (const [key, count] of Object.entries(metrics.counters)) {
    list.append(element("dt", names[key] || key), element("dd", count));
  }
  list.append(element("dt", "向量检索"), element("dd", metrics.vector_retrieval === "not_configured" ? "未配置" : metrics.vector_retrieval));
  list.append(element("dt", "缓存命中率"), element("dd", metrics.cache_hit_rate ?? "未启用缓存"));
  output.append(list);
}

const scopeKeys = [
  "game_id", "game_version", "driver_id", "driver_version", "backend_id", "backend_version", "framework_version",
  "protocol_version",
];
const scope = values => Object.fromEntries(scopeKeys.filter(key => values[key]).map(key => [key, values[key]]));
const sessionPath = id => "context/sessions/" + pathId(id);
function renderOverview(output, summary) {
  function distribution(title, entries) {
    if (!entries.length) return;
    output.append(element("h3", title));
    const list = element("dl");
    const scale = Math.max(1, ...entries.map(([, count]) => count));
    for (const [label, count] of entries) {
      const bar = element("meter");
      bar.max = scale;
      bar.value = count;
      bar.setAttribute("aria-label", label);
      const value = element("dd");
      value.append(bar, document.createTextNode(" " + count));
      list.append(element("dt", label), value);
    }
    output.append(list);
  }
  const translated = counts => Object.entries(counts).map(([name, count]) => [translate(name), count]);
  distribution("知识领域分布", translated(summary.domain_counts));
  distribution("知识状态分布", translated(summary.status_counts));
  distribution("近七日激活结果（UTC）", summary.activation_trend.flatMap(day => [
    [day.date + " 成功", day.succeeded], [day.date + " 未解决", day.unresolved],
  ]));
  for (const [title, items] of [
    ["最近发布", summary.recent_releases.map(item => ({...item, title: item.package_id, created_at: item.published_at}))],
    ["近期激活", summary.recent_activations.map(item => ({...item, event_type: item.action}))],
    ["有未解决知识的会话", summary.unresolved_sessions.map(item => ({...item, summary: "必需知识缺项 " + item.unresolved_count}))],
    ["失败校验", summary.failed_validations.map(item => ({...item,
      [item.kind === "candidate" ? "candidate_id" : "change_set_id"]: item.record_id}))],
  ]) {
    if (items.length) {
      output.append(element("h3", title));
      renderList(output, items);
    }
  }
}

const actions = {
  async overview(output) {
    const [summary, changes] = await Promise.all([
      api("system/overview", null, true), api("change-sets", null, true),
    ]);
    const cards = element("div", undefined, "cards");
    for (const [name, value] of [
      ["知识包", summary.package_count], ["可访问知识", summary.knowledge_count],
      ["活动会话", summary.active_sessions], ["待处理索引任务", summary.pending_index_jobs],
      ["变更草稿", changes.items.filter(item => item.status === "draft").length],
      ["服务状态", translate(summary.active_generation ? "ready" : "empty")],
      ["索引代次", summary.active_generation || "—"],
    ]) {
      const card = element("div", undefined, "metric");
      card.append(element("span", name), element("strong", value));
      cards.append(card);
    }
    output.replaceChildren(cards);
    output.append(element("h3", "最近知识变更"));
    renderList(output, changes.items.slice(0, 5));
    renderOverview(output, summary);
  },
  async packages(output) { render(output, await api("packages", null, true)); },
  async "package-history"(output) { render(output, await api("packages?all_versions=true", null, true)); },
  async sessions(output) { render(output, await api("context/sessions")); },
  async health(output) { render(output, await api("system/health")); },
  async identity(output) { render(output, await api("agents/me")); },
  async index(output) { render(output, await api("index/status")); },
  async "index-audit"(output) { render(output, await api("index/audit")); },
  async "governance-audit"(output) {
    if (!project) throw new Error("查看审核记录需要在连接栏填写项目 ID。");
    render(output, await api("governance/audit", null, true));
  },
  async scan(output) { await indexJob(output, "scan"); },
  async rebuild(output) { await indexJob(output, "rebuild"); },
  async candidates(output) { render(output, await api("candidates", null, true)); },
  async "change-sets"(output) { render(output, await api("change-sets", null, true)); },
  async revalidations(output) { render(output, await api("revalidations", null, true)); },
};

async function indexJob(output, operation) {
  let job = await api("index/" + operation, {});
  render(output, job);
  for (let attempt = 0; attempt < 20 && ["queued", "running"].includes(job.status); attempt++) {
    await new Promise(resolve => setTimeout(resolve, 400));
    job = await api("index/jobs/" + pathId(job.job_id));
    render(output, job);
  }
  if (job.status === "succeeded") {
    render(output, job.result);
    output.prepend(element("p", "任务完成 · " + job.job_id, "meta"));
  }
}

const draftEditorState = new WeakMap();

function readFileChanges(value) {
  const changes = JSON.parse(value || "[]");
  if (!Array.isArray(changes)) throw new Error("文件变更 JSON 必须是数组。");
  return changes;
}

function draftFile(form) {
  return {kind: form.elements.draft_kind.value, content: form.elements.draft_content.value};
}

function draftStatus(form, message, details) {
  const status = form.querySelector("[data-draft-status]");
  status.replaceChildren(element("span", message));
  if (details) status.append(raw(details, "查看校验详情"));
}

async function validateDraftFile(file) {
  const result = await api("knowledge/validate-draft", file);
  if (!result.valid || result.kind !== file.kind) throw new Error("校验服务未确认此文件。");
  return result;
}

function renderDraftProjections(form, projections) {
  const output = form.querySelector("[data-draft-projections]");
  output.replaceChildren();
  if (!projections?.length) return;
  const preview = element("details");
  preview.append(element("summary", "预览知识投影"));
  for (const projection of projections) {
    preview.append(element("h3", translate(projection.name)));
    if (projection.path) preview.append(element("code", projection.path));
    if (projection.content !== undefined) preview.append(element("pre", projection.content));
  }
  output.append(preview);
}

function editorState(form) {
  if (!draftEditorState.has(form)) draftEditorState.set(form, {validation: 0, suggestions: 0});
  return draftEditorState.get(form);
}

function queueDraftValidation(form) {
  const state = editorState(form);
  clearTimeout(state.validationTimer);
  const revision = ++state.validation;
  const file = draftFile(form);
  renderDraftProjections(form, []);
  if (!file.content.trim()) {
    draftStatus(form, "");
    return;
  }
  draftStatus(form, "正在校验…");
  state.validationTimer = setTimeout(async () => {
    try {
      const result = await validateDraftFile(file);
      if (form.isConnected && revision === state.validation) {
        draftStatus(form, "校验通过。");
        renderDraftProjections(form, result.projections);
      }
    } catch (error) {
      if (form.isConnected && revision === state.validation) draftStatus(form, error.message, error.details);
    }
  }, 350);
}

function queueDraftSuggestions(form, manual) {
  const state = editorState(form);
  clearTimeout(state.suggestionTimer);
  const revision = ++state.suggestions;
  const output = form.querySelector("[data-draft-suggestions]");
  output.replaceChildren();
  const editor = form.elements.draft_content;
  const caret = editor.selectionStart;
  const prefix = editor.value.slice(0, caret).match(/[A-Za-z0-9][A-Za-z0-9_.:-]*$/)?.[0] || "";
  const query = manual ? form.elements.draft_relation.value.trim() : prefix;
  if (!credential || query.length < 2 || !manual && !prefix.includes(".")) return;
  const idPrefix = query.includes(".") && /^[A-Za-z0-9][A-Za-z0-9_.:-]*$/.test(query);
  const text = editor.value;
  const remainder = text.slice(caret).match(/^[A-Za-z0-9_.:-]*/)[0];
  state.suggestionTimer = setTimeout(async () => {
    try {
      const result = await api("knowledge/search", {query, catalog: true, limit: idPrefix ? 100 : 8}, true);
      if (!form.isConnected || revision !== state.suggestions) return;
      const ids = new Set();
      for (const item of result.items) {
        const id = item.knowledge_id;
        if (typeof id !== "string" || ids.has(id) || idPrefix && !id.toLowerCase().startsWith(query.toLowerCase())) continue;
        ids.add(id);
        const button = element("button", id, "secondary");
        button.type = "button";
        if (item.title) button.title = item.title;
        button.addEventListener("click", () => {
          if (!manual && (editor.value !== text || editor.selectionStart !== caret)) return;
          const start = manual ? editor.selectionStart : caret - prefix.length;
          const end = manual ? editor.selectionEnd : caret + remainder.length;
          editor.setRangeText(id, start, end, "end");
          editor.focus();
          output.replaceChildren();
          queueDraftValidation(form);
        });
        output.append(button);
        if (ids.size === 8) break;
      }
      if (manual && !ids.size) output.append(element("span", "没有匹配的可访问知识 ID。", "meta"));
    } catch (error) {
      if (manual && form.isConnected && revision === state.suggestions) output.append(element("span", error.message, "meta"));
    }
  }, 240);
}

workspace.addEventListener("input", event => {
  const form = event.target.closest('form[data-form="change-draft"]');
  if (!form) return;
  if (event.target.name === "draft_relation") queueDraftSuggestions(form, true);
  if (event.target.name === "draft_content" || event.target.name === "draft_kind") {
    queueDraftValidation(form);
    queueDraftSuggestions(form, false);
  }
});

workspace.addEventListener("click", async event => {
  const button = event.target.closest("[data-draft-append]");
  if (!button) return;
  const form = button.form;
  const state = editorState(form);
  clearTimeout(state.validationTimer);
  const revision = ++state.validation;
  const path = form.elements.draft_path.value.trim();
  const file = draftFile(form);
  const operation = form.elements.draft_operation.value;
  button.disabled = true;
  try {
    if (form.elements.source_commit.value.trim()) throw new Error("清除外部 Git 提交后再加入手动文件变更。");
    if (!path || !file.content.trim()) throw new Error("请填写包内文件路径和文件内容。");
    draftStatus(form, "正在校验…");
    const result = await validateDraftFile(file);
    if (!form.isConnected || revision !== state.validation) return;
    if (form.elements.source_commit.value.trim() || path !== form.elements.draft_path.value.trim()
        || operation !== form.elements.draft_operation.value) throw new Error("文件设置已变化，请重新加入。");
    const changes = readFileChanges(form.elements.changes.value);
    const index = changes.findIndex(change => change?.path === path);
    const entry = {path, operation, content: file.content};
    if (index === -1) changes.push(entry);
    else changes[index] = entry;
    form.elements.changes.value = JSON.stringify(changes, null, 2);
    renderDraftProjections(form, result.projections);
    draftStatus(form, "已加入文件变更 " + path);
  } catch (error) {
    if (form.isConnected && revision === state.validation) draftStatus(form, error.message, error.details);
  } finally {
    button.disabled = false;
  }
});

const forms = {
  package: (values, action) => api("packages/" + action, {path: values.path}),
  "package-version": (values, action) => api("packages/" + pathId(values.id) + "/" + pathId(values.version) + "/" + action, {}),
  search(values) {
    const filter = Object.fromEntries(["package_id", "type", "confidence"].filter(key => values[key])
      .map(key => [key, values[key]]));
    return api("knowledge/search", {query: values.query, scope: {...scope(values), domains: splitIds(values.domains),
      ...(values.knowledge_package_version ? {knowledge_package_version: values.knowledge_package_version} : {})},
      metadata_filters: {...filter, statuses: [values.status], tags: splitIds(values.tags)},
      catalog: true, include_snippets: true, limit: 20, offset: (Number(values.page) - 1) * 20}, true);
  },
  unit: (values, action) => api("knowledge/" + pathId(values.id) +
    ({impact: "/impact", activations: "/activations"}[action] || "?catalog=true"), null, true),
  async activation(values, action) {
    const payload = {scope: scope(values), query: values.query, token_budget: Number(values.budget), mode: values.mode,
      mandatory_ids: splitIds(values.mandatory_ids), explicit_ids: splitIds(values.explicit_ids),
      excluded_ids: splitIds(values.excluded_ids), skill_ids: splitIds(values.skill_ids)};
    if (values.projection_id) payload.projection_overrides = {[values.projection_id]: values.projection};
    if (action !== "execute") return api("activation/plan", payload, true);
    if (!project) throw new Error("建立会话需要在连接栏填写项目 ID。");
    return api("activation/execute", {...payload, task_id: values.task || "web-" + crypto.randomUUID()}, true);
  },
  async session(values, action, form) {
    const path = sessionPath(values.id);
    let result;
    if (action === "status") {
      result = await api(path);
    } else if (action === "history") {
      if (values.revision === "") throw new Error("请输入要查看的历史修订号。");
      return api(path + "/bundle?revision=" + encodeURIComponent(values.revision));
    } else if (action === "bundle" || action === "events") {
      result = await api(path + "/" + action);
    } else {
      if (values.revision === "") throw new Error("先读取上下文以取得当前修订号。");
      const input = {revision: Number(values.revision)};
      if (action === "expand") Object.assign(input, {query: values.query, explicit_ids: splitIds(values.ids)});
      if (action === "deactivate") input.knowledge_ids = splitIds(values.ids);
      if (action === "close" && values.summary) input.summary = values.summary;
      result = await api(path + "/" + action, input);
    }
    if (result.context_revision !== undefined) form.elements.revision.value = result.context_revision;
    return result;
  },
  snapshot(values, action) {
    if (action === "read") return api("context/snapshots/" + pathId(values.snapshot));
    if (action === "revoke") return api("context/snapshots/" + pathId(values.snapshot) + "/revoke", {});
    if (values.revision === "") throw new Error("请输入要分享的会话修订号。");
    return api(sessionPath(values.session) + "/snapshots", {revision: Number(values.revision), summary: values.summary,
      principal_ids: splitIds(values.recipients), knowledge_ids: splitIds(values.ids),
      evidence_ids: splitIds(values.evidence), visibility: "shared"});
  },
  sources: (values, action) => api("knowledge/" + pathId(values.id) + "/" + action, null, true),
  artifact: values => api("artifacts", {artifact_type: values.type, title: values.title, content: values.content,
    visibility: values.visibility, ...(values.repository ? {repository: values.repository} : {}),
    ...(values.commit ? {commit: values.commit} : {}), ...(values.path ? {path: values.path} : {})}, true),
  acquisition: values => api("acquisition/jobs", {artifact_refs: splitIds(values.ids), scope: scope(values),
    visibility: values.visibility, ...(values.target ? {proposed_knowledge_id: values.target} : {})}, true),
  candidate(values, action) {
    const path = "candidates/" + pathId(values.id) + "/" + action;
    if (action === "bind-evidence") return api(path, {artifact_id: values.artifact,
      line: Number(values.line), stance: values.stance}, true);
    if (action === "validation-plan") return api(path, {checks: splitIds(values.checks)}, true);
    return api(path, action === "resolve-conflict" ? {reason: values.reason} : {}, true);
  },
  "change-draft"(values, _action, form) {
    const data = {title: values.title, package_path: values.package_path,
      ...(values.candidate_id ? {candidate_id: values.candidate_id} : {})};
    if (values.source_commit) return api("change-sets", {...data, source_commit: values.source_commit}, true);
    const changes = readFileChanges(values.changes);
    const content = form.elements.draft_content.value;
    if (content.trim() && !changes.some(change => change?.path === values.draft_path
        && change.operation === values.draft_operation && change.content === content)) {
      throw new Error("当前编辑的文件尚未加入文件变更。");
    }
    return api("change-sets", {...data, changes}, true);
  },
  async review(values, action, form) {
    const path = values.category + "/" + pathId(values.id);
    if (action !== "read" && values.category !== "change-sets") throw new Error("请选中一条变更记录。");
    if (action !== "read" && values.revision === "") throw new Error("先查看变更以取得修订号。");
    if (["approve", "reject"].includes(action) && !values.reason) throw new Error("请填写审核理由。");
    const result = action === "read" ? await api(path) : await api(path + "/" + action,
      {revision: Number(values.revision), ...(values.reason ? {reason: values.reason} : {})});
    if (result.revision !== undefined) form.elements.revision.value = result.revision;
    if (result.changes) {
      const editor = workspace.querySelector('form[data-form="change-edit"]');
      editor.elements.id.value = result.change_set_id;
      editor.elements.revision.value = result.revision;
      editor.elements.changes.value = JSON.stringify(result.changes, null, 2);
    }
    return result;
  },
  "change-edit": values => api("change-sets/" + pathId(values.id),
    {revision: Number(values.revision), changes: JSON.parse(values.changes)}, false, "PATCH"),
  async revalidate(values, action, form) {
    const path = "revalidations/" + pathId(values.id);
    if (action !== "read" && values.revision === "") throw new Error("请先读取当前复验修订号。");
    const task = action === "read" ? await api(path) : await api(path + "/validate", {
      revision: Number(values.revision), artifact_refs: splitIds(values.artifacts), checks: splitIds(values.checks),
    });
    form.elements.revision.value = task.revision;
    return task;
  },
  job: values => api("index/jobs/" + pathId(values.id)),
  "index-rollback": values => api("index/rollback", {generation: Number(values.generation)}),
};

async function perform(output, button, handler) {
  if (button) button.disabled = true;
  output.replaceChildren(element("p", "正在读取…", "meta"));
  const started = performance.now();
  try {
    await handler();
    showStatus("请求完成 · " + Math.round(performance.now() - started) + " ms");
  } catch (error) {
    output.replaceChildren(element("p", error.message));
    if (error.details) output.append(raw(error.details, "查看失败详情"));
    showStatus("请求未完成", true);
  } finally {
    if (button) button.disabled = false;
  }
}

function showPage() {
  const selected = location.hash.slice(1);
  const page = Object.hasOwn(pages, selected) ? selected : "overview";
  document.querySelector("#page-title").textContent = pages[page][0];
  document.querySelector("#page-description").textContent = pages[page][1];
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === "#" + page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  workspace.replaceChildren(document.querySelector("#" + page).content.cloneNode(true));
  if (credential && ["overview", "packages", "sessions"].includes(page)) {
    const output = workspace.querySelector(".output");
    void perform(output, null, () => actions[page](output));
  }
}

connection.addEventListener("submit", async event => {
  event.preventDefault();
  credential = tokenInput.value;
  project = connection.elements.project.value.trim();
  tokenInput.value = "";
  generation++;
  try {
    const result = await api("system/health");
    disconnect.hidden = false;
    showStatus("已连接 · " + translate(result.status));
    showPage();
  } catch (error) {
    credential = "";
    disconnect.hidden = true;
    showPage();
    showStatus(error.message, true);
  }
});
disconnect.addEventListener("click", () => {
  credential = "";
  project = "";
  generation++;
  disconnect.hidden = true;
  showPage();
  showStatus("已断开。");
});
workspace.addEventListener("click", event => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const output = button.closest(".card").querySelector(".output");
  void perform(output, button, () => actions[button.dataset.action](output));
});
workspace.addEventListener("submit", event => {
  event.preventDefault();
  const form = event.target;
  const output = form.querySelector(".output");
  const values = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
  void perform(output, event.submitter, async () => {
    render(output, await forms[form.dataset.form](values, event.submitter?.value, form));
  });
});
window.addEventListener("hashchange", showPage);
showPage();
connect.disabled = false;
