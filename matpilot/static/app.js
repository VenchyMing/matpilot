import { renderStructure, elementColor } from "./viewer.js";
import { createResearchPages } from "./research.js";
import { createImportPage } from "./importer.js";
import { createModelingPage } from "./modeling.js";
import { createDataSafety } from "./data-safety.js";
import { createAssistant } from "./assistant.js";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const escape = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (char) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[char],
  );
const icon = (name) => /* HTML */ `<i data-lucide="${name}"></i>`;
const number = (value, digits = 3) =>
  value == null
    ? "未记录"
    : Number(value).toLocaleString("en-US", { maximumFractionDigits: digits });
const time = (value) =>
  new Date(value).toLocaleString("zh-CN", { hour12: false });
const main = $("#main");
const state = {
  materials: [],
  projects: [],
  cleanups: [],
  selected: new Set(),
  total: 0,
  generation: 0,
  activeMaterial: "",
  spectrumTransfer: null,
};
const navigation = [
  [
    "研究数据",
    [
      ["overview", "工作区概览", "layout-dashboard"],
      ["materials", "材料数据库", "database"],
      ["import", "导入数据", "upload"],
      ["projects", "研究项目", "folder"],
    ],
  ],
  [
    "分析与计算",
    [
      ["structure", "晶体结构", "box"],
      ["modeling", "建模工作台", "atom"],
      ["convert", "结构转换", "repeat-2"],
      ["xrd", "XRD 模拟", "chart-no-axes-combined"],
      ["spectra", "光谱分析", "activity"],
      ["mechanical", "力学性能", "gauge"],
      ["compare", "材料对比", "columns-3"],
      ["analyses", "分析记录", "history"],
      ["assistant", "研究助手", "messages-square"],
    ],
  ],
  [
    "集成与管理",
    [
      ["query", "高级检索", "search-code"],
      ["mp", "Materials Project", "globe-2"],
      ["mcp", "MCP 工具", "plug"],
      ["ai-config", "模型连接", "key-round"],
      ["ai-audit", "AI 调用审计", "shield-check"],
      ["events", "操作日志", "list-checks"],
      ["trash", "回收站", "trash-2"],
      ["settings", "系统与备份", "settings-2"],
    ],
  ],
];
$("#navigation").innerHTML = navigation
  .map(
    ([group, items]) =>
      /* HTML */ `<div class="nav-group">${group}</div>
        ${items
          .map(
            ([id, label, symbol]) =>
              /* HTML */ `<a class="nav-link" data-route="${id}" href="#/${id}"
                >${icon(symbol)}${label}</a
              >`,
          )
          .join("")}`,
  )
  .join("");

async function api(path, options = {}) {
  const headers = { "X-MatPilot": "1", ...options.headers };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.body);
  }
  const response = await fetch("/api" + path, { ...options, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail =
      typeof body.detail === "string"
        ? body.detail
        : JSON.stringify(body.detail || response.statusText);
    throw new Error(detail);
  }
  return response.json();
}

function toast(message) {
  $("#toast").textContent = message;
  $("#toast").classList.add("visible");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => $("#toast").classList.remove("visible"), 5000);
}

function icons() {
  window.lucide?.createIcons();
}
function bind(selector, event, action) {
  $$(selector).forEach((element) =>
    element.addEventListener(event, async (e) => {
      if (event === "submit") e.preventDefault();
      const button =
        event === "submit"
          ? element.querySelector("button[type=submit]")
          : element.closest("button");
      if (button) button.disabled = true;
      try {
        await action(e, element);
      } catch (error) {
        toast(error.message);
      } finally {
        if (button?.isConnected && !button.hasAttribute("data-managed-busy"))
          button.disabled = false;
        icons();
      }
    }),
  );
}

function header(title, subtitle = "", actions = "") {
  return /* HTML */ `<div class="page-heading">
    <div>
      <div class="eyebrow">MATERIALS WORKSPACE</div>
      <h1>${title}</h1>
      <div class="subline">${subtitle}</div>
    </div>
    <div class="actions">${actions}</div>
  </div>`;
}
function button(id, label, symbol = "arrow-right", primary = false) {
  return /* HTML */ `<button id="${id}" class="${primary ? "primary" : ""}">
    ${icon(symbol)}${label}
  </button>`;
}
function section(title, content, action = "") {
  return /* HTML */ `<section class="section">
    <div class="section-header">
      <h2>${title}</h2>
      ${action}
    </div>
    ${content}
  </section>`;
}
function empty(label = "暂无数据", symbol = "inbox") {
  return /* HTML */ `<div class="empty">
    ${icon(symbol)}
    <div>${label}</div>
    <div class="actions empty-actions">
      <a href="#/import">导入材料</a
      ><button data-demo-workflow>${icon("flask-conical")}运行示例流程</button
      ><a href="#/mp">从 Materials Project 导入</a>
    </div>
  </div>`;
}

function workflowBar(id, current) {
  return `<nav class="workflow-bar" aria-label="材料分析流程">${[
    ["structure", "查看结构", "box"],
    ["modeling", "建模与计算输入", "atom"],
    ["convert", "转换 POSCAR", "repeat-2"],
    ["xrd", "XRD 与实测对比", "chart-no-axes-combined"],
  ]
    .map(
      ([page, label, symbol], i) =>
        `<a href="#/${page}/${id}" ${page === current ? 'aria-current="step"' : ""}><span>${i + 1}</span>${icon(symbol)}${label}</a>`,
    )
    .join("")}</nav>`;
}
function table(headers, rows) {
  return /* HTML */ `<div class="table-wrap">
    <table>
      <thead>
        <tr>
          ${headers.map((h) => /* HTML */ `<th>${h}</th>`).join("")}
        </tr>
      </thead>
      <tbody>
        ${rows
          .map(
            (row) =>
              /* HTML */ `<tr>
                ${row.map((cell) => /* HTML */ `<td>${cell}</td>`).join("")}
              </tr>`,
          )
          .join("")}
      </tbody>
    </table>
  </div>`;
}
function field(label, control) {
  return /* HTML */ `<div class="field">
    <label>${label}</label>${control}
  </div>`;
}
function option(value, label, selected = false) {
  return /* HTML */ `<option
    value="${escape(value)}"
    ${selected ? "selected" : ""}
  >
    ${escape(label)}
  </option>`;
}
function materialSelect(id = "material", selected = "") {
  return /* HTML */ `<select id="${id}" aria-label="材料">
    ${state.materials
      .map((m) => option(m.id, `${m.formula} / ${m.name}`, selected === m.id))
      .join("")}
  </select>`;
}
function projectSelect(id = "project", selected = "") {
  return /* HTML */ `<select id="${id}" aria-label="研究项目">
    ${option("", "未分配项目")}${state.projects
      .map((p) => option(p.id, p.name, p.id === selected))
      .join("")}
  </select>`;
}
function kv(items) {
  return /* HTML */ `<dl class="kv">
    ${items
      .map(
        ([key, value]) =>
          /* HTML */ `<dt>${escape(key)}</dt>
            <dd>${value}</dd>`,
      )
      .join("")}
  </dl>`;
}
function tags(values) {
  return values
    .map(
      (tag) =>
        /* HTML */ `<span class="tag ${tag === "演示" ? "amber" : "green"}"
          >${escape(tag)}</span
        >`,
    )
    .join("");
}
async function downloadBlob(name, blob) {
  if (window.pywebview?.api?.save_file) {
    try {
      const encoded = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(",", 2)[1]);
        reader.onerror = () => reject(new Error("无法读取导出内容"));
        reader.readAsDataURL(blob);
      });
      const result = await window.pywebview.api.save_file(name, encoded);
      if (result.saved) toast("已保存 " + result.name);
    } catch (error) {
      toast("保存失败：" + error.message);
    }
    return;
  }
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function downloadText(name, text, type = "text/plain;charset=utf-8") {
  return downloadBlob(name, new Blob([text], { type }));
}
async function downloadUrl(name, url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("导出失败，请重试");
  return downloadBlob(name, await response.blob());
}
function downloadJson(name, data) {
  return downloadText(name, JSON.stringify(data, null, 2), "application/json");
}
function exportRows(name, columns, rows) {
  const cell = (value) => `"${String(value ?? "").replaceAll('"', '""')}"`;
  return downloadText(
    name,
    "\uFEFF" +
      [columns, ...rows].map((row) => row.map(cell).join(",")).join("\r\n"),
    "text/csv;charset=utf-8",
  );
}
function setupChart(id, type, data, options = {}) {
  const chart = new Chart(document.getElementById(id), {
    type,
    data,
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: {
        legend: { display: false },
        tooltip: { backgroundColor: "#2d4242" },
      },
      scales: {
        x: {
          grid: { display: false },
          ticks: { color: "#879298", font: { size: 10 } },
        },
        y: {
          grid: { color: "#edf1f2" },
          border: { display: false },
          ticks: { color: "#879298", font: { size: 10 } },
        },
      },
      ...options,
    },
  });
  state.cleanups.push(() => chart.destroy());
  return chart;
}
function setupViewer(id, summary) {
  try {
    const viewer = renderStructure(document.getElementById(id), summary);
    state.cleanups.push(() => viewer.dispose());
    return viewer;
  } catch (error) {
    document.getElementById(id).innerHTML = empty(
      "三维视图需要启用浏览器 WebGL",
      "box",
    );
    return null;
  }
}
function legend(summary) {
  return /* HTML */ `<div class="legend">
    ${summary.elements
      .map(
        (e) =>
          /* HTML */ `<span class="legend-item"
            ><span class="swatch" style="background:${elementColor(e)}"></span
            >${escape(e)}</span
          >`,
      )
      .join("")}
  </div>`;
}

async function refreshData() {
  const [materials, projects] = await Promise.all([
    api("/materials?limit=500"),
    api("/projects"),
  ]);
  state.materials = materials.items;
  state.total = materials.total;
  state.projects = projects;
}

function materialRows(materials, checkbox = false) {
  return materials.map((m) => [
    ...(checkbox
      ? [
          /* HTML */ `<input
            type="checkbox"
            class="material-check"
            aria-label="选择 ${escape(m.name)}"
            value="${m.id}"
            ${state.selected.has(m.id) ? "checked" : ""}
          />`,
        ]
      : []),
    /* HTML */ `<a href="#/material/${m.id}" class="formula"
      >${escape(m.formula)}</a
    >`,
    /* HTML */ `<a href="#/material/${m.id}">${escape(m.name)}</a>`,
    escape(m.spacegroup),
    number(m.density),
    number(m.band_gap),
    tags(m.tags),
    /* HTML */ `<a
      href="#/material/${m.id}"
      title="打开材料"
      aria-label="打开 ${escape(m.name)}"
      >${icon("arrow-up-right")}</a
    >`,
  ]);
}

async function overview() {
  const [analyses, events] = await Promise.all([
    api("/analyses"),
    api("/events"),
  ]);
  const elements = [...new Set(state.materials.flatMap((m) => m.elements))];
  const metrics = [
    [state.total, "材料记录", "database", "本地数据库"],
    [state.projects.length, "研究项目", "folder", "已归档项目"],
    [elements.length, "元素覆盖", "atom", "当前前 500 条记录"],
    [analyses.length, "分析记录", "chart-no-axes-combined", "最近 200 条"],
  ];
  main.innerHTML =
    header(
      "研究工作区",
      "材料数据、结构与分析结果",
      button("load-demo", "载入示例材料", "flask-conical") +
        button("go-import", "导入材料", "plus", true),
    ) +
    `<section class="start-workflow"><div><h2>${state.total ? "继续材料分析" : "开始第一项材料研究"}</h2>
      <p class="subline">Si · Cu · Al · Fe · NaCl · MgO · SrTiO₃ · C · Ge</p>
      <div class="actions"><button class="primary" data-demo-workflow>${icon("play")}一键体验完整流程</button>
      <a href="#/import">导入自己的结构</a><a href="#/mechanical">分析拉伸数据</a></div></div>
      <div class="workflow-summary"><span>晶体结构</span>${icon("chevron-right")}<span>格式转换</span>${icon("chevron-right")}<span>XRD 对比</span>${icon("chevron-right")}<span>导出图表</span>
      <small>示例晶体与合成对比谱 · 非实测数据</small></div></section>` +
    /* HTML */ `<div class="metric-row">
      ${metrics
        .map(
          ([value, label, symbol, note]) =>
            /* HTML */ `<div class="metric">
              <div class="metric-label">${icon(symbol)}${label}</div>
              <div class="metric-number">${value}</div>
              <div class="metric-foot">${note}</div>
            </div>`,
        )
        .join("")}
    </div>` +
    /* HTML */ `<div class="grid-two">
      ${section(
        "晶体空间群",
        '<div class="chart-area small"><canvas id="group-chart"></canvas></div>',
        "<small>材料数</small>",
      )}${section(
        "最近活动",
        events.length
          ? events
              .slice(0, 4)
              .map(
                (e) =>
                  /* HTML */ `<div class="event-row">
                    <span class="muted"
                      >${time(e.created_at).split(" ")[0]}</span
                    ><span>${escape(e.action)}</span
                    ><span class="mono">${escape(e.subject)}</span>
                  </div>`,
              )
              .join("")
          : empty("尚无操作记录"),
      )}
    </div>` +
    section(
      "最近材料",
      state.materials.length
        ? table(
            ["化学式", "名称", "空间群", "密度 g/cm³", "带隙 eV", "标签", ""],
            materialRows(state.materials.slice(0, 6)),
          )
        : empty("载入示例或导入第一个结构"),
      '<a href="#/materials">全部材料 →</a>',
    );
  const groups = {};
  state.materials.forEach((m) => {
    groups[m.spacegroup] = (groups[m.spacegroup] || 0) + 1;
  });
  setupChart(
    "group-chart",
    "bar",
    {
      labels: Object.keys(groups),
      datasets: [
        {
          data: Object.values(groups),
          backgroundColor: ["#6ba897", "#819ead", "#c6ae72", "#a69dba"],
          borderRadius: 3,
          maxBarThickness: 42,
        },
      ],
    },
    {
      scales: {
        y: {
          beginAtZero: true,
          ticks: { precision: 0 },
          grid: { color: "#eff2f3" },
        },
        x: { grid: { display: false } },
      },
    },
  );
  bind("#load-demo", "click", async () => {
    const result = await api("/demo", { method: "POST" });
    toast(
      result.created
        ? `已载入 ${result.created} 个理想晶体示例`
        : result.message,
    );
    await route();
  });
  bind("#go-import", "click", () => {
    location.hash = "#/import";
  });
}

async function materialsPage() {
  const params = new URLSearchParams(location.hash.split("?")[1] || "");
  main.innerHTML =
    header(
      "材料数据库",
      `${state.total} 条材料记录`,
      button("compare-selected", "对比所选", "columns-3") +
        button("export-csv", "导出 CSV", "download"),
    ) +
    /* HTML */ `<section class="section">
      <div class="toolbar">
        <div class="search">
          ${icon("search")}<input
            id="search"
            placeholder="名称、化学式或标签"
            aria-label="搜索材料"
          />
        </div>
        <select id="element" aria-label="元素筛选">
          ${option("", "全部元素")}${[
            ...new Set(state.materials.flatMap((m) => m.elements)),
          ]
            .sort()
            .map((e) => option(e, e))
            .join("")}</select
        ><select id="project-filter" aria-label="项目筛选">
          ${option("", "全部项目")}${state.projects
            .map((p) => option(p.id, p.name, p.id === params.get("project")))
            .join("")}</select
        >${button("filter", "检索", "search")}
      </div>
      <div id="material-table"></div>
      <div class="pagination">
        <span id="page-summary"></span>
        <div class="actions">
          <button class="icon-button" id="prev" title="上一页">
            ${icon("chevron-left")}</button
          ><button class="icon-button" id="next" title="下一页">
            ${icon("chevron-right")}
          </button>
        </div>
      </div>
    </section>`;
  let offset = 0;
  const filters = () =>
    new URLSearchParams({
      query: $("#search").value,
      element: $("#element").value,
      project_id: $("#project-filter").value,
    });
  async function load() {
    const batch = await api(
      "/materials?" + filters() + `&limit=15&offset=${offset}`,
    );
    $("#material-table").innerHTML = batch.items.length
      ? table(
          ["", "化学式", "名称", "空间群", "密度 g/cm³", "带隙 eV", "标签", ""],
          materialRows(batch.items, true),
        )
      : empty("没有匹配的材料");
    $("#page-summary").textContent =
      `共 ${batch.total} 条 · 已选择 ${state.selected.size} 条 · 第 ${Math.floor(offset / 15) + 1} 页`;
    $("#prev").disabled = offset === 0;
    $("#next").disabled = offset + 15 >= batch.total;
    bind(".material-check", "change", (e, element) => {
      element.checked
        ? state.selected.add(element.value)
        : state.selected.delete(element.value);
      $("#page-summary").textContent =
        `共 ${batch.total} 条 · 已选择 ${state.selected.size} 条 · 第 ${Math.floor(offset / 15) + 1} 页`;
    });
    icons();
  }
  bind("#filter", "click", async () => {
    offset = 0;
    await load();
  });
  bind("#search", "keydown", async (e) => {
    if (e.key === "Enter") {
      offset = 0;
      await load();
    }
  });
  bind("#prev", "click", async () => {
    offset = Math.max(0, offset - 15);
    await load();
  });
  bind("#next", "click", async () => {
    offset += 15;
    await load();
  });
  bind("#export-csv", "click", () => {
    return downloadUrl(
      "materials.csv",
      "/api/materials/export.csv?" + filters(),
    );
  });
  bind("#compare-selected", "click", () => {
    if (state.selected.size < 2 || state.selected.size > 6)
      throw new Error("请选择 2 至 6 个材料");
    location.hash = "#/compare";
  });
  await load();
}

async function materialPage(id) {
  const record = await api("/materials/" + id);
  const summary = record.summary;
  state.activeMaterial = id;
  main.innerHTML =
    header(
      `${escape(record.name)} <span class="formula">${escape(record.formula)}</span>`,
      `${escape(record.id)} · ${escape(record.source)}`,
      button("edit-record", "编辑记录", "pencil") +
        button("open-report", "材料报告", "file-text", true),
    ) +
    workflowBar(id, "") +
    /* HTML */ `<div class="grid-detail">
      ${section(
        "晶体结构",
        '<div id="crystal" class="structure-canvas"><span class="structure-label">UNIT CELL / Å</span></div>' +
          legend(summary),
        '<a href="#/structure/' + id + '">结构工作台 →</a>',
      )}${section(
        "材料属性",
        kv([
          [
            "空间群",
            `${escape(summary.spacegroup)} (${summary.spacegroup_number})`,
          ],
          ["晶系", escape(summary.crystal_system)],
          ["原子数", summary.nsites],
          ["晶胞体积", `${number(summary.volume)} Å³`],
          ["密度", `${number(summary.density)} g/cm³`],
          [
            "带隙",
            record.band_gap == null
              ? "未记录"
              : number(record.band_gap) + " eV",
          ],
          ["研究项目", escape(record.project_name || "未分配")],
          ["标签", tags(record.tags)],
        ]),
      )}
    </div>` +
    section(
      "来源与研究备注",
      kv([
        ["导入时间", time(record.created_at)],
        [
          "原始文件校验",
          /* HTML */ `<span class="mono"
            >${escape(record.source_hash || "内置或派生结构")}</span
          >`,
        ],
      ]) +
        /* HTML */ `<p>
          ${escape(record.notes || "暂无备注").replaceAll("\n", "<br>")}
        </p>`,
      '<button class="icon-button danger" id="delete-record" title="删除材料" aria-label="删除材料">' +
        icon("trash-2") +
        "</button>",
    );
  setupViewer("crystal", summary);
  bind("#open-report", "click", () => {
    location.hash = "#/report/" + id;
  });
  bind("#edit-record", "click", () => {
    const dialog = $("#dialog");
    dialog.innerHTML = /* HTML */ `<form id="edit-form">
      <h2>编辑材料记录</h2>
      <p class="muted">${escape(record.id)}</p>
      ${field(
        "材料名称",
        /* HTML */ `<input
          id="edit-name"
          required
          maxlength="120"
          value="${escape(record.name)}"
        />`,
      )}${field(
        "研究项目",
        projectSelect("edit-project", record.project_id),
      )}${field(
        "标签，英文逗号分隔",
        /* HTML */ `<input
          id="edit-tags"
          value="${escape(record.tags.join(", "))}"
        />`,
      )}${field(
        "带隙 eV",
        /* HTML */ `<input
          id="edit-gap"
          type="number"
          step="any"
          min="0"
          max="100"
          value="${record.band_gap ?? ""}"
        />`,
      )}${field(
        "研究备注与数据依据",
        /* HTML */ `<textarea id="edit-notes">
${escape(record.notes)}</textarea
        >`,
      )}
      <div class="actions">
        <button type="button" id="cancel-edit">取消</button
        ><button type="submit" class="primary">${icon("check")}保存</button>
      </div>
    </form>`;
    dialog.showModal();
    bind("#cancel-edit", "click", () => dialog.close());
    bind("#edit-form", "submit", async () => {
      await api("/materials/" + id, {
        method: "PATCH",
        body: {
          name: $("#edit-name").value,
          project_id: $("#edit-project").value || null,
          tags: $("#edit-tags")
            .value.split(",")
            .map((t) => t.trim())
            .filter(Boolean),
          notes: $("#edit-notes").value,
          band_gap:
            $("#edit-gap").value === "" ? null : Number($("#edit-gap").value),
        },
      });
      dialog.close();
      toast("记录已保存");
      await route();
    });
  });
  bind("#delete-record", "click", () => {
    const dialog = $("#dialog");
    dialog.innerHTML = /* HTML */ `<h2>移入回收站：${escape(record.name)}</h2>
      <p>材料可在回收站恢复，原始文件和分析历史保留。</p>
      <div class="actions">
        ${button("cancel-delete", "取消", "x")}${button(
          "confirm-delete",
          "移入回收站",
          "trash-2",
        )}
      </div>`;
    dialog.showModal();
    bind("#cancel-delete", "click", () => dialog.close());
    bind("#confirm-delete", "click", async () => {
      await api("/materials/" + id, { method: "DELETE" });
      state.selected.delete(id);
      dialog.close();
      location.hash = "#/materials";
    });
  });
}

async function importPage() {
  return batchImportPage();
}

async function structurePage(id) {
  if (!state.materials.length) {
    main.innerHTML = header("晶体结构") + empty("请先导入材料");
    return;
  }
  const chosen = id || state.activeMaterial || state.materials[0].id;
  state.activeMaterial = chosen;
  const record = await api("/materials/" + chosen);
  const s = record.summary;
  main.innerHTML =
    header(
      "晶体结构",
      `${escape(record.formula)} · ${s.nsites} 个原子 · ${escape(s.spacegroup)}`,
      '<button class="icon-button" id="view-reset" title="重置视角">' +
        icon("rotate-ccw") +
        '</button><button class="icon-button" id="view-rotate" title="切换自动旋转">' +
        icon("pause") +
        '</button><button class="icon-button" id="view-save" title="下载结构图">' +
        icon("camera") +
        "</button>",
    ) +
    workflowBar(chosen, "structure") +
    /* HTML */ `<div class="grid-tool">
      ${section(
        "结构参数",
        field("材料", materialSelect("material", chosen)) +
          kv(
            Object.entries(s.lattice).map(([k, v]) => [
              k,
              number(v, 5) + (["a", "b", "c"].includes(k) ? " Å" : "°"),
            ]),
          ) +
          '<div class="notice">有序周期晶体 · 分数坐标</div>',
      )}${section(
        "晶胞视图",
        '<div id="crystal" class="structure-canvas"><span class="structure-label">UNIT CELL / Å</span></div>' +
          legend(s),
      )}
    </div>` +
    section(
      "原子坐标",
      table(
        ["序号", "元素", "x", "y", "z"],
        s.sites.map((site, i) => [
          i + 1,
          escape(site.element),
          ...site.fractional.map((n) => number(n, 6)),
        ]),
      ),
    );
  const viewer = setupViewer("crystal", s);
  bind("#material", "change", (e) => {
    location.hash = "#/structure/" + e.target.value;
  });
  bind("#view-reset", "click", () => viewer?.reset());
  bind("#view-rotate", "click", (e, element) => {
    const active = viewer?.toggle();
    element.innerHTML = icon(active ? "pause" : "play");
  });
  bind("#view-save", "click", () => {
    if (!viewer) return;
    return downloadUrl(record.formula + ".png", viewer.image());
  });
}

async function convertPage(id) {
  if (!state.materials.length) {
    main.innerHTML = header("结构转换") + empty("还没有可转换的结构");
    return;
  }
  const chosen = id || state.activeMaterial || state.materials[0].id;
  state.activeMaterial = chosen;
  main.innerHTML =
    header("结构转换", "格式互转与整数倍超胞") +
    workflowBar(chosen, "convert") +
    /* HTML */ `<div class="grid-tool">
      ${section(
        "转换设置",
        field("材料", materialSelect("material", chosen)) +
          field(
            "导出格式",
            `<select id="export-format">
              <option value="cif">CIF</option>
              <option value="poscar" selected>POSCAR</option>
              <option value="xyz">Extended XYZ</option>
              <option value="lammps-data">LAMMPS atomic data</option>
            </select>`,
          ) +
          button("convert-preview", "生成文本", "repeat-2", true) +
          '<div class="notice warning">LAMMPS 导出仅含原子数据；势函数和计算脚本需另行配置。</div>',
      )}${section(
        "导出预览",
        '<pre id="export-preview">尚未生成</pre>',
        button("download-structure", "下载文件", "download"),
      )}
    </div>` +
    section(
      "超胞构建",
      /* HTML */ `<div class="field-row three">
          ${["a", "b", "c"]
            .map((n) =>
              field(
                n + " 方向倍数",
                /* HTML */ `<input
                  type="number"
                  id="factor-${n}"
                  min="1"
                  max="8"
                  value="2"
                  step="1"
                />`,
              ),
            )
            .join("")}
        </div>
        <div class="actions">
          ${button("super-preview", "计算超胞", "boxes")}${button(
            "super-save",
            "保存为新材料",
            "plus",
            true,
          )}
        </div>
        <div id="super-result"></div>`,
    );
  let generated;
  $("#download-structure").disabled = true;
  const invalidate = () => {
    generated = null;
    $("#download-structure").disabled = true;
    $("#export-preview").textContent = "参数已变更，请重新生成";
  };
  bind("#material, #export-format", "change", invalidate);
  bind("#material", "change", (e) => {
    state.activeMaterial = e.target.value;
    location.hash = "#/convert/" + e.target.value;
  });
  bind("#convert-preview", "click", async () => {
    generated = await api("/tools/call", {
      method: "POST",
      body: {
        name: "convert_structure",
        arguments: {
          material_id: $("#material").value,
          fmt: $("#export-format").value,
        },
      },
    });
    $("#export-preview").textContent = generated.text;
    $("#download-structure").disabled = false;
  });
  bind("#download-structure", "click", () => {
    if (generated) return downloadText(generated.filename, generated.text);
  });
  async function transform(save) {
    const result = await api("/transform", {
      method: "POST",
      body: {
        material_id: $("#material").value,
        factors: ["a", "b", "c"].map((n) => Number($("#factor-" + n).value)),
        save,
      },
    });
    $("#super-result").innerHTML = /* HTML */ `<div class="notice">
      ${result.summary.nsites} 个原子 · ${number(result.summary.volume)} Å³ ·
      ${escape(result.summary.spacegroup)}${result.material_id
        ? ` · <a href="#/material/${result.material_id}">打开新材料 →</a>`
        : ""}
    </div>`;
    if (save) {
      await refreshData();
      toast("超胞已保存");
    }
  }
  bind("#super-preview", "click", () => transform(false));
  bind("#super-save", "click", () => transform(true));
}

function drawXrd(result, target = "xrd-result") {
  return research.drawXrd(result, target);
}

function demoSpectrum() {
  return (
    "x,y\n" +
    Array.from({ length: 401 }, (_, i) => {
      const x = 100 + i * 2;
      const gaussian = (center, width) =>
        Math.exp(-(((x - center) / width) ** 2) / 2);
      const y =
        8 +
        x * 0.009 +
        65 * gaussian(310, 18) +
        100 * gaussian(520, 24) +
        42 * gaussian(710, 30) +
        0.5 * Math.sin(i * 1.7);
      return `${x},${y.toFixed(6)}`;
    }).join("\n")
  );
}

function drawSpectrum(result, target = "spectrum-result") {
  document.getElementById(target).innerHTML =
    /* HTML */ `<div class="section-header"><h2>光谱结果</h2>
      <span class="tag green">${result.points} 点 · ${result.peaks.length} 个峰</span>
      </div><div class="chart-area"><canvas id="spectrum-chart"></canvas></div>` +
    table(
      ["峰位 x", "校正后峰高", "显著度", "半显著度宽度"],
      result.peaks.map((p) => [
        number(p.position, 4),
        number(p.height, 4),
        number(p.prominence, 4),
        number(p.width_half_prominence, 4),
      ]),
    );
  return setupChart(
    "spectrum-chart",
    "line",
    {
      datasets: [
        {
          label: "原始强度",
          data: result.x.map((x, i) => ({ x, y: result.raw[i] })),
          borderColor: "#b8c5ce",
          borderWidth: 1,
          pointRadius: 0,
        },
        {
          label: "基线",
          data: result.x.map((x, i) => ({ x, y: result.baseline[i] })),
          borderColor: "#c5ac78",
          borderWidth: 1,
          borderDash: [4, 3],
          pointRadius: 0,
        },
        {
          label: "校正强度",
          data: result.x.map((x, i) => ({ x, y: result.corrected[i] })),
          borderColor: "#128774",
          borderWidth: 1.7,
          pointRadius: 0,
        },
      ],
    },
    {
      plugins: {
        legend: { display: true, labels: { boxWidth: 14, font: { size: 10 } } },
      },
      scales: {
        x: {
          type: "linear",
          title: { display: true, text: "x / 原始数据单位" },
          grid: { display: false },
        },
        y: {
          title: { display: true, text: "强度 / 原始数据单位" },
          grid: { color: "#edf1f2" },
        },
      },
    },
  );
}

async function spectraPage() {
  const transfer = state.spectrumTransfer;
  main.innerHTML =
    header(
      "光谱分析",
      "两列 CSV · 平滑 · 端点线性基线 · 峰识别",
      button("spectrum-export", "导出结果", "download"),
    ) +
    /* HTML */ `<div class="grid-tool">
      ${section(
        "分析参数",
        field(
          "光谱文件",
          '<input type="file" id="spectrum-file" accept=".csv,.txt">',
        ) +
          button("spectrum-demo", "载入合成光谱", "flask-conical") +
          "<p></p>" +
          field(
            "记录名称",
            '<input id="spectrum-name" value="光谱分析" maxlength="120">',
          ) +
          field(
            "平滑窗口 / 点",
            '<input id="smooth" type="number" min="1" max="101" step="2" value="7">',
          ) +
          field(
            "相对显著度",
            '<input id="prominence" type="number" min="0.001" max="1" step="0.01" value="0.10">',
          ) +
          '<div class="field"><label class="check"><input id="baseline" type="checkbox" checked>扣除端点线性基线</label></div>' +
          button("spectrum-run", "分析光谱", "play", true) +
          '<div class="notice warning">峰识别结果不等同于物相或化学态鉴定。宽度按半显著度计算。</div>',
      )}
      <section class="section" id="spectrum-result">
        ${empty("等待载入光谱", "activity")}
      </section>
    </div>`;
  let text = transfer?.text || "",
    result,
    chart;
  $("#spectrum-export").disabled = true;
  if (transfer) {
    $("#spectrum-name").value = transfer.name;
    $("#spectrum-result").innerHTML =
      `<div class="notice">已载入 ${escape(transfer.name)} · <a href="#/analyses/${transfer.parent_analysis_id}">来源分析记录</a></div>`;
  }
  let parentAnalysisId = transfer?.parent_analysis_id || null;
  bind("#spectrum-file", "change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (file.size > 2000000) throw new Error("光谱文件不能超过 2 MB");
    text = await file.text();
    parentAnalysisId = null;
    state.spectrumTransfer = null;
    $("#spectrum-name").value = file.name;
    toast("已载入 " + file.name);
  });
  bind("#spectrum-demo", "click", () => {
    text = demoSpectrum();
    parentAnalysisId = null;
    state.spectrumTransfer = null;
    $("#spectrum-name").value = "合成三峰光谱";
    toast("已载入合成光谱，非实测数据");
  });
  bind("#spectrum-run", "click", async () => {
    if (!text) throw new Error("请先载入光谱");
    result = await api("/spectrum", {
      method: "POST",
      body: {
        text,
        name: $("#spectrum-name").value,
        prominence: Number($("#prominence").value),
        smooth: Number($("#smooth").value),
        baseline: $("#baseline").checked,
        parent_analysis_id: parentAnalysisId,
      },
    });
    chart?.destroy();
    chart = drawSpectrum(result);
    $("#spectrum-export").disabled = false;
    toast("分析完成，已保存记录");
  });
  bind("#spectrum-export", "click", () =>
    downloadJson("spectrum-analysis.json", result),
  );
}

async function comparePage() {
  main.innerHTML =
    header(
      "材料对比",
      "同一结构来源下的属性比较",
      button("compare-export", "导出对比", "download"),
    ) +
    section(
      "选择材料",
      /* HTML */ `<div class="checklist">
          ${state.materials
            .map(
              (m) =>
                /* HTML */ `<label class="check"
                  ><input
                    class="compare-check"
                    type="checkbox"
                    value="${m.id}"
                    ${state.selected.has(m.id) ? "checked" : ""}
                  />${escape(m.formula)} / ${escape(m.name)}</label
                >`,
            )
            .join("")}
        </div>
        ${button("compare-run", "更新对比", "columns-3", true)}`,
    ) +
    '<section class="section" id="comparison">' +
    empty("请选择 2 至 6 个材料") +
    "</section>";
  let selected = [];
  $("#compare-export").disabled = true;
  async function compare() {
    const ids = $$(".compare-check:checked").map((el) => el.value);
    if (ids.length < 2 || ids.length > 6)
      throw new Error("请选择 2 至 6 个材料");
    state.selected = new Set(ids);
    selected = await Promise.all(ids.map((id) => api("/materials/" + id)));
    const rows = [
      [
        "化学式",
        ...selected.map(
          (m) => /* HTML */ `<span class="formula">${escape(m.formula)}</span>`,
        ),
      ],
      ["空间群", ...selected.map((m) => escape(m.spacegroup))],
      ["原子数", ...selected.map((m) => m.nsites)],
      ["密度 g/cm³", ...selected.map((m) => number(m.density))],
      ["体积 Å³", ...selected.map((m) => number(m.volume))],
      ["带隙 eV", ...selected.map((m) => number(m.band_gap))],
      ["数据来源", ...selected.map((m) => escape(m.source))],
    ];
    $("#comparison").innerHTML = table(
      ["属性", ...selected.map((m) => escape(m.name))],
      rows,
    );
    $("#compare-export").disabled = false;
  }
  bind("#compare-run", "click", compare);
  bind("#compare-export", "click", () =>
    downloadJson("material-comparison.json", selected),
  );
  if (state.selected.size >= 2 && state.selected.size <= 6) await compare();
}

async function projectsPage() {
  main.innerHTML =
    header(
      "研究项目",
      `${state.projects.length} 个项目`,
      button("create-project", "新建项目", "plus", true),
    ) +
    (state.projects.length
      ? /* HTML */ `<div class="project-grid">
          ${state.projects
            .map(
              (p) =>
                /* HTML */ `<article class="project-item">
                  ${icon("folder")}
                  <h3>${escape(p.name)}</h3>
                  <p>${escape(p.description || "暂无项目描述")}</p>
                  <div class="project-count">
                    <span>${p.material_count} 个材料</span
                    ><a href="#/materials?project=${p.id}">查看材料 →</a>
                  </div>
                </article>`,
            )
            .join("")}
        </div>`
      : empty("暂无研究项目", "folder"));
  bind("#create-project", "click", () => {
    const dialog = $("#dialog");
    dialog.innerHTML = /* HTML */ `<form id="project-form">
      <h2>新建研究项目</h2>
      <p></p>
      ${field(
        "项目名称",
        '<input id="project-name" required maxlength="80">',
      )}${field(
        "项目描述",
        '<textarea id="project-description" maxlength="1000"></textarea>',
      )}
      <div class="actions">
        <button type="button" id="project-cancel">取消</button
        ><button type="submit" class="primary">创建项目</button>
      </div>
    </form>`;
    dialog.showModal();
    bind("#project-cancel", "click", () => dialog.close());
    bind("#project-form", "submit", async () => {
      await api("/projects", {
        method: "POST",
        body: {
          name: $("#project-name").value,
          description: $("#project-description").value,
        },
      });
      dialog.close();
      toast("项目已创建");
      await route();
    });
  });
}

async function queryPage() {
  main.innerHTML =
    header(
      "高级检索",
      "本地数据库 · 只读查询 · 最多返回 500 行",
      button("query-export", "导出 CSV", "download"),
    ) +
    section(
      "查询语句",
      '<textarea id="sql" class="code" spellcheck="false" aria-label="SQL 查询">' +
        "SELECT formula, spacegroup, density, volume, source\nFROM materials\n" +
        "WHERE density &gt; 3\nORDER BY density DESC</textarea>" +
        '<div class="split-actions"><span class="subline">' +
        "materials · projects · analyses · events</span>" +
        button("query-run", "执行查询", "play", true) +
        "</div>",
    ) +
    '<section class="section" id="query-result">' +
    empty("等待执行查询", "search-code") +
    "</section>";
  let result;
  $("#query-export").disabled = true;
  bind("#query-run", "click", async () => {
    try {
      result = await api("/query", {
        method: "POST",
        body: { sql: $("#sql").value },
      });
      $("#query-result").innerHTML =
        /* HTML */ `<div class="section-header"><h2>查询结果
          <span class="pill-count">${result.rows.length} 行</span></h2>
          <small>${result.truncated ? "结果已截断至 500 行" : "查询完成"}</small></div>` +
        (result.rows.length
          ? table(
              result.columns.map(escape),
              result.rows.map((row) =>
                row.map((cell) => escape(cell == null ? "NULL" : cell)),
              ),
            )
          : empty("没有匹配记录"));
      $("#query-export").disabled = false;
    } catch (error) {
      $("#query-result").innerHTML = /* HTML */ `<div class="notice error">
        ${escape(error.message)}
      </div>`;
      $("#query-export").disabled = true;
      throw error;
    }
  });
  bind("#query-export", "click", () =>
    exportRows("query.csv", result.columns, result.rows),
  );
}

async function analysesPage(id) {
  if (id) {
    const record = await api("/analyses/" + id);
    const params = { ...record.parameters };
    delete params.structure;
    delete params.parent_structure;
    delete params.experiment_text;
    main.innerHTML =
      header(
        escape(record.name),
        `${escape(record.id)} · ${time(record.created_at)}`,
        button("analysis-export", "导出记录", "download") +
          button("analysis-pack", "复核包", "package") +
          button("analysis-repro", "复现校验", "shield-check", true),
      ) +
      section(
        "运行参数",
        /* HTML */ `<pre>${escape(JSON.stringify(params, null, 2))}</pre>`,
      ) +
      '<section id="analysis-chart" class="section"></section>' +
      '<section id="analysis-repro-out" class="section" style="display:none"></section>';
    const result = { ...record.result, analysis_id: record.id };
    if (record.kind === "XRD") drawXrd(result, "analysis-chart");
    else if (record.kind === "拉伸")
      research.drawMechanical(result, "analysis-chart");
    else if (["建模", "计算输入", "LAMMPS"].includes(record.kind))
      modeling.renderRun(result, "analysis-chart");
    else if (record.kind === "光谱") drawSpectrum(result, "analysis-chart");
    else
      $("#analysis-chart").innerHTML =
        `<pre>${escape(JSON.stringify(result, null, 2))}</pre>`;
    bind("#analysis-export", "click", () => downloadJson(id + ".json", record));
    bind("#analysis-pack", "click", () =>
      window.open("/api/analyses/" + id + "/review-pack.zip"),
    );
    bind("#analysis-repro", "click", async () => {
      const out = $("#analysis-repro-out");
      out.style.display = "";
      out.innerHTML = "<p>正在按冻结参数重新计算并对比…</p>";
      try {
        const check = await api("/analyses/" + id + "/reproduce", {
          method: "POST",
        });
        out.innerHTML = `<h3>复现校验：${escape(check.status)}</h3>
          <p>对比数值 ${check.numeric_compared} 项 · 最大绝对偏差 ${check.max_abs_diff} · 最大相对偏差 ${check.max_rel_diff}</p>
          ${check.version_check ? `<p>软件版本：${escape(check.version_check.recorded || "未记录")} → ${escape(check.version_check.current)} · ${escape(check.version_check.status)}</p>` : ""}
          ${check.diffs.length ? `<pre>${escape(JSON.stringify(check.diffs, null, 2))}</pre>` : ""}
          <p class="notice">${escape(check.note)}</p>
          <a href="#/analyses/${check.analysis_id}">查看复核记录 ${escape(check.analysis_id)} →</a>`;
      } catch (error) {
        out.innerHTML = `<p class="notice">${escape(error.message)}</p>`;
      }
    });
    return;
  }
  const records = await api("/analyses");
  main.innerHTML =
    header("分析记录", "最近 200 次计算结果与输入参数") +
    section(
      "跨机器复核",
      field(
        "复核包 ZIP（不超过 64 MB）",
        '<input id="review-pack-file" type="file" accept=".zip,application/zip">',
      ) +
        '<div class="actions">' +
        button("review-pack-import", "导入并复现", "shield-check", true) +
        '</div><div id="review-pack-result" aria-live="polite"></div>' +
        '<p class="subline">校验逐文件 SHA256，只使用包内参数与原始数据重算；原电脑的记录无需存在。</p>',
    ) +
    section(
      "历史分析",
      records.length
        ? table(
            ["分析编号", "名称", "类别", "时间", ""],
            records.map((r) => [
              /* HTML */ `<span class="mono">${escape(r.id)}</span>`,
              escape(r.name),
              /* HTML */ `<span
                class="tag ${r.kind === "XRD" ? "green" : "blue"}"
                >${escape(r.kind)}</span
              >`,
              time(r.created_at),
              /* HTML */ `<a href="#/analyses/${r.id}">查看结果 →</a>`,
            ]),
          )
        : empty("暂无分析记录"),
    );
  bind("#review-pack-import", "click", async () => {
    const file = $("#review-pack-file").files[0];
    if (!file) throw new Error("请选择复核包 ZIP");
    if (file.size > 64 * 1024 * 1024) throw new Error("复核包不能超过 64 MB");
    const out = $("#review-pack-result");
    out.innerHTML = "<p>正在校验复核包并独立复算…</p>";
    const form = new FormData();
    form.append("file", file);
    try {
      const report = await api("/review-packs/import", {
        method: "POST",
        body: form,
      });
      const check = report.check;
      out.innerHTML = `<div class="notice">完整性校验${escape(report.integrity)} · ${report.files_verified} 个文件 · 复现结果：${escape(check.status)}</div>
        <p>软件版本：${escape(check.version_check.recorded || "未记录")} → ${escape(check.version_check.current)} · ${escape(check.version_check.status)}</p>
        ${check.diffs.length ? `<pre>${escape(JSON.stringify(check.diffs, null, 2))}</pre>` : ""}
        <p class="notice">${escape(check.note)}</p>
        <div class="actions"><a href="#/analyses/${report.imported_analysis_id}">查看导入记录 →</a><a href="#/analyses/${check.analysis_id}">查看复核记录 →</a></div>`;
    } catch (error) {
      out.innerHTML = `<p class="notice">${escape(error.message)}</p>`;
    }
  });
}

async function mpPage() {
  main.innerHTML =
    header("Materials Project", "在线材料数据源") +
    /* HTML */ `<div class="grid-tool">
      ${section(
        "数据库检索",
        field(
          "化学式",
          '<input id="mp-formula" value="Si" placeholder="例如 Si、TiO2">',
        ) +
          field(
            "API 密钥",
            '<input id="mp-key" type="password" autocomplete="off" placeholder="或使用 MP_API_KEY 环境变量">',
          ) +
          button("mp-search", "查询材料", "search", true) +
          '<div class="notice">密钥不写入数据库。远端数据保留 MP 编号作为来源。</div>',
      )}
      <section class="section" id="mp-result">
        ${empty("尚未查询远端数据库", "globe-2")}
      </section>
    </div>`;
  bind("#mp-search", "click", async () => {
    try {
      const results = await api("/mp/search", {
        method: "POST",
        body: {
          formula: $("#mp-formula").value.trim(),
          api_key: $("#mp-key").value,
        },
      });
      $("#mp-result").innerHTML = results.length
        ? table(
            ["编号", "化学式", "带隙 eV", "Ehull eV/atom", ""],
            results.map((r) => [
              escape(r.material_id),
              escape(r.formula_pretty),
              number(r.band_gap),
              number(r.energy_above_hull),
              /* HTML */ `<button
                class="mp-import"
                data-id="${escape(r.material_id)}"
              >
                ${icon("download")}导入
              </button>`,
            ]),
          )
        : empty("未检索到材料");
      bind(".mp-import", "click", async (e, element) => {
        const result = await api("/mp/import", {
          method: "POST",
          body: {
            material_id: element.dataset.id,
            api_key: $("#mp-key").value,
          },
        });
        toast("已导入 " + result.formula);
        await refreshData();
      });
    } catch (error) {
      $("#mp-result").innerHTML = /* HTML */ `<div class="notice error">
        ${escape(error.message)}
      </div>`;
      throw error;
    }
  });
}

async function mcpPage() {
  const [tools, config] = await Promise.all([
    api("/tools"),
    api("/mcp-config"),
  ]);
  main.innerHTML =
    header(
      "MCP 工具工作台",
      `${tools.length} 个工具 · 本地 stdio 服务`,
      button("config-export", "下载连接配置", "download"),
    ) +
    /* HTML */ `<div class="grid-two">
      ${section(
        "工具目录",
        tools
          .map(
            (t) =>
              /* HTML */ `<div class="tool-row">
                <span
                  >${escape(t.label)}<small class="mono"
                    >${escape(t.name)}</small
                  ></span
                ><span class="tag ${t.access === "只读" ? "green" : "amber"}"
                  >${escape(t.access)}</span
                >
              </div>`,
          )
          .join(""),
      )}${section(
        "工具调用",
        field(
          "工具",
          /* HTML */ `<select id="tool">
            ${tools.map((t) => option(t.name, t.label)).join("")}
          </select>`,
        ) +
          field(
            "参数 JSON",
            '<textarea id="arguments" class="code" spellcheck="false"></textarea>',
          ) +
          button("tool-call", "执行工具", "play", true),
      )}
    </div>` +
    section("返回结果", '<pre id="tool-output">尚未调用</pre>') +
    section(
      "连接配置",
      /* HTML */ `<pre>${escape(JSON.stringify(config, null, 2))}</pre>`,
    );
  const select = () => {
    const args = { ...tools.find((t) => t.name === $("#tool").value).example };
    if ("material_id" in args) args.material_id = state.materials[0]?.id || "";
    $("#arguments").value = JSON.stringify(args, null, 2);
  };
  select();
  bind("#tool", "change", select);
  bind("#tool-call", "click", async () => {
    try {
      const result = await api("/tools/call", {
        method: "POST",
        body: {
          name: $("#tool").value,
          arguments: JSON.parse($("#arguments").value),
        },
      });
      $("#tool-output").textContent = JSON.stringify(result, null, 2);
    } catch (error) {
      $("#tool-output").textContent = error.message;
      throw error;
    }
  });
  bind("#config-export", "click", () =>
    downloadJson("matpilot-mcp.json", config),
  );
}

async function eventsPage() {
  const events = await api("/events");
  main.innerHTML =
    header(
      "操作日志",
      "最近 200 条本地操作记录",
      button("events-export", "导出日志", "download"),
    ) +
    section(
      "操作记录",
      events.length
        ? table(
            ["序号", "操作", "对象", "详情", "时间"],
            events.map((e) => [
              e.id,
              /* HTML */ `<span class="tag green">${escape(e.action)}</span>`,
              escape(e.subject),
              escape(e.detail),
              time(e.created_at),
            ]),
          )
        : empty("暂无日志"),
    );
  bind("#events-export", "click", () =>
    downloadJson("matpilot-events.json", events),
  );
}

async function settingsPage() {
  const status = await api("/status");
  main.innerHTML =
    header(
      "系统与备份",
      "MatPilot V" + status.version,
      button("shutdown", "关闭服务", "power") +
        button("backup", "下载完整备份", "database-backup", true),
    ) +
    /* HTML */ `<div class="grid-two">
      ${section(
        "运行状态",
        kv([
          [
            "数据库状态",
            /* HTML */ `<span class="tag green"
              >${escape(status.database)}</span
            >`,
          ],
          ["数据库版本", status.schema_version],
          [
            "数据目录",
            /* HTML */ `<span class="mono">${escape(status.data_dir)}</span>`,
          ],
          ["MP 环境变量", status.mp_configured ? "已配置" : "未配置"],
          ["服务范围", "127.0.0.1 本机"],
        ]),
      )}${section(
        "计算组件",
        table(
          ["组件", "版本"],
          Object.entries(status.packages).map(([k, v]) => [
            escape(k),
            /* HTML */ `<span class="mono">${escape(v)}</span>`,
          ]),
        ),
      )}
    </div>` +
    section(
      "备份范围",
      kv([
        ["结构与材料记录", "materials.sqlite3"],
        ["原始文件", "originals/"],
        ["备份清单", "manifest.json"],
      ]) +
        '<div class="notice">备份包含回收站、分析快照和原始文件。恢复到独立目录，不覆盖当前工作区。</div>',
    ) +
    dataSafety.recoveryMarkup();
  dataSafety.bindRecovery();
  bind("#backup", "click", () => {
    toast("正在生成备份");
    return downloadUrl("matpilot-backup.zip", "/api/backup");
  });
  bind("#shutdown", "click", () => {
    const dialog = $("#dialog");
    dialog.innerHTML = /* HTML */ `<h2>关闭本地服务</h2>
      <p>已保存的数据会保留。下次双击启动程序可继续使用。</p>
      <div class="actions">
        ${button("cancel-stop", "取消", "x")}${button(
          "confirm-stop",
          "确认关闭",
          "power",
        )}
      </div>`;
    dialog.showModal();
    bind("#cancel-stop", "click", () => dialog.close());
    bind("#confirm-stop", "click", async () => {
      await api("/shutdown", { method: "POST" });
      dialog.close();
      $("#service-state").textContent = "已关闭";
      toast("服务已关闭，可以关闭此页面");
    });
  });
}

async function reportPage(id) {
  const record = await api("/materials/" + id);
  main.innerHTML =
    header(
      "材料报告",
      `${escape(record.name)} · ${escape(record.formula)}`,
      button("report-save", "下载 HTML 报告", "download", true),
    ) +
    '<section class="section"><iframe title="材料报告预览" id="report-frame" class="report-preview" sandbox="allow-same-origin"></iframe></section>';
  const response = await fetch("/api/report/" + id);
  if (!response.ok) throw new Error("报告生成失败");
  const text = await response.text();
  $("#report-frame").srcdoc = text;
  bind("#report-save", "click", () =>
    downloadText(record.id + "-report.html", text, "text/html;charset=utf-8"),
  );
}

const ui = {
  $,
  main,
  state,
  api,
  header,
  section,
  field,
  button,
  empty,
  table,
  number,
  escape,
  icon,
  materialSelect,
  projectSelect,
  bind,
  toast,
  setupChart,
  downloadUrl,
  downloadJson,
  exportRows,
  workflowBar,
};
const research = createResearchPages(ui);
const batchImportPage = createImportPage(ui);
const modeling = createModelingPage(ui);
const dataSafety = createDataSafety(ui);
const assistant = createAssistant(ui);
const pages = {
  overview,
  materials: materialsPage,
  material: materialPage,
  import: importPage,
  structure: structurePage,
  modeling: modeling.page,
  convert: convertPage,
  xrd: research.xrdPage,
  mechanical: research.mechanicalPage,
  spectra: spectraPage,
  compare: comparePage,
  projects: projectsPage,
  query: queryPage,
  analyses: analysesPage,
  mp: mpPage,
  mcp: mcpPage,
  events: eventsPage,
  settings: settingsPage,
  trash: dataSafety.trashPage,
  assistant: assistant.page,
  "ai-config": assistant.configPage,
  "ai-audit": assistant.auditPage,
  report: reportPage,
};

async function route() {
  const generation = ++state.generation;
  state.cleanups.splice(0).forEach((cleanup) => cleanup());
  const [page = "overview", id] = location.hash
    .replace(/^#\//, "")
    .split("?")[0]
    .split("/");
  const key = page || "overview";
  const item = navigation
    .flatMap((group) => group[1])
    .find((item) => item[0] === key);
  $("#crumb").textContent = item?.[1] || "材料详情";
  $$(".nav-link").forEach((link) =>
    link.classList.toggle(
      "active",
      link.dataset.route === key ||
        (["material", "report"].includes(key) &&
          link.dataset.route === "materials"),
    ),
  );
  $("#sidebar").classList.remove("open");
  main.innerHTML = '<div class="loader">正在读取工作区…</div>';
  try {
    await refreshData();
    if (generation !== state.generation) return;
    await (pages[key] || overview)(id);
    $("#service-state").textContent = "已连接";
    icons();
  } catch (error) {
    if (generation !== state.generation) return;
    main.innerHTML =
      header("暂时无法打开页面") +
      /* HTML */ `<div class="notice error">${escape(error.message)}</div>` +
      button("retry", "重新加载", "refresh-cw");
    bind("#retry", "click", route);
    icons();
  }
}

$("#menu").addEventListener("click", () =>
  $("#sidebar").classList.toggle("open"),
);
$("#refresh").addEventListener("click", route);
let demoRunning = false;
document.addEventListener("click", async (e) => {
  const trigger = e.target.closest("[data-demo-workflow]");
  if (!trigger || demoRunning) return;
  demoRunning = true;
  trigger.disabled = true;
  toast("正在载入示例晶体并生成衍射对比结果…");
  try {
    const result = await api("/demo/workflow", { method: "POST" });
    state.activeMaterial = result.material_id;
    toast("示例流程已完成，合成对比谱与分析记录已保存");
    location.hash = `#/xrd/${result.material_id}?analysis=${result.analysis_id}`;
  } catch (error) {
    toast(error.message);
  } finally {
    demoRunning = false;
    trigger.disabled = false;
  }
});
window.addEventListener("hashchange", route);
document.addEventListener("click", (e) => {
  if (
    window.innerWidth <= 820 &&
    !e.target.closest("#sidebar") &&
    !e.target.closest("#menu")
  )
    $("#sidebar").classList.remove("open");
});
await route();
