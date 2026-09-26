import { renderStructure } from "./viewer.js";
import { createJobPanel } from "./jobs.js";

export function createModelingPage(ui) {
  const jobs = createJobPanel(ui);
  const {
    $,
    main,
    state,
    api,
    header,
    section,
    field,
    button,
    table,
    number,
    escape,
    icon,
    materialSelect,
    bind,
    toast,
    downloadUrl,
    setupChart,
  } = ui;
  const input = (id, value, step = "any", min = "", max = "") =>
    `<input id="${id}" type="number" value="${value}" step="${step}" min="${min}" max="${max}" aria-label="${id}">`;
  const value = (id) => Number($("#" + id).value);
  const cellFields = (cell) =>
    `<div class="model-cell">${["a", "b", "c", "alpha", "beta", "gamma"]
      .map((k) =>
        field(
          k + (["a", "b", "c"].includes(k) ? " / Å" : " / °"),
          input("cell-" + k, cell[k]),
        ),
      )
      .join("")}</div>`;
  const cellValue = () =>
    Object.fromEntries(
      ["a", "b", "c", "alpha", "beta", "gamma"].map((k) => [
        k,
        value("cell-" + k),
      ]),
    );
  const three = (prefix, values, labels = ["x", "y", "z"]) =>
    `<div class="field-row three">${values.map((n, i) => field(labels[i], input(prefix + i, n))).join("")}</div>`;
  const triple = (prefix) => [0, 1, 2].map((i) => value(prefix + i));

  function renderRun(result, target) {
    if (result.status && result.task) return jobs.show(result, target);
    const host = $("#" + target);
    if (result.manifest) {
      host.innerHTML =
        `<div class="notice warning">已生成输入，尚未执行计算。${escape(result.manifest.notes)}</div>` +
        `<div class="actions">${button("input-download", "下载输入包", "download", true)}</div>` +
        `<p>待准备：${result.manifest.required_files_or_engines.map(escape).join(" · ")}</p>` +
        Object.entries(result.files)
          .map(
            ([name, text]) =>
              `<details><summary>${escape(name)}</summary><pre>${escape(text)}</pre></details>`,
          )
          .join("");
      bind("#input-download", "click", () =>
        downloadUrl(
          result.analysis_id + "-inputs.zip",
          "/api/analyses/" + result.analysis_id + "/inputs.zip",
        ),
      );
      return;
    }
    host.innerHTML =
      `<div class="notice">${escape(result.summary.formula)} · ${result.summary.nsites} 原子 · ${number(result.summary.volume)} Å³</div>` +
      (result.material_id
        ? `<div class="actions"><a href="#/modeling/${result.material_id}">继续编辑</a><a href="#/structure/${result.material_id}">查看结构</a><a href="#/convert/${result.material_id}">导出结构</a><a href="#/xrd/${result.material_id}">模拟 XRD</a></div>`
        : "") +
      (result.warnings || [])
        .map((w) => `<div class="notice warning">${escape(w)}</div>`)
        .join("");
    if (result.optimization) {
      const opt = result.optimization;
      host.innerHTML +=
        `<div class="notice ${opt.converged ? "" : "warning"}">${opt.converged ? "达到力收敛阈值" : "尚未收敛"} · ${escape(opt.note)}</div><div class="chart-area"><canvas id="relax-chart"></canvas></div>` +
        table(
          ["步数", "能量 / eV", "最大力 / eV·Å⁻¹"],
          opt.trajectory.map((p) => [
            p.step,
            number(p.energy_ev, 6),
            number(p.fmax_ev_angstrom, 6),
          ]),
        );
      setupChart("relax-chart", "line", {
        labels: opt.trajectory.map((p) => p.step),
        datasets: [
          {
            label: "Energy / eV",
            data: opt.trajectory.map((p) => p.energy_ev),
            borderColor: "#327b76",
            pointRadius: 2,
          },
        ],
      });
    }
  }

  async function page(id) {
    const chosen = id || state.activeMaterial || state.materials[0]?.id;
    let record = chosen ? await api("/materials/" + chosen) : null;
    if (chosen) state.activeMaterial = chosen;
    let tab = record ? "edit" : "build";
    let viewer,
      preview,
      request,
      endpoint,
      revision = 0,
      saved = false,
      working = false;
    const defaultCell = {
      a: 3.615,
      b: 3.615,
      c: 3.615,
      alpha: 90,
      beta: 90,
      gamma: 90,
    };
    const currentGeneration = state.generation;
    const alive = () => currentGeneration === state.generation;
    main.innerHTML =
      header(
        "建模工作台",
        record
          ? escape(record.name) + " · " + escape(record.formula)
          : "新建晶体",
      ) +
      `<div class="model-source">${field("母结构", record ? materialSelect("model-material", chosen) : '<span class="muted">尚未选择</span>')}
      <div class="actions">${button("model-copper", "载入铜示例", "flask-conical")}</div></div>` +
      `<div class="model-tabs" role="tablist" aria-label="建模任务">${[
        ["build", "创建晶体"],
        ["edit", "编辑与缺陷"],
        ["cell", "晶胞与表面"],
        ["relax", "本地弛豫"],
        ["inputs", "计算输入"],
        ["engine", "LAMMPS 任务"],
      ]
        .map(
          ([key, label]) =>
            `<button role="tab" data-model-tab="${key}" aria-selected="false" ${!record && key !== "build" ? "disabled" : ""}>${label}</button>`,
        )
        .join("")}</div>` +
      `<div class="model-layout"><div id="model-controls"></div><div class="model-scene"><div class="model-viewbar"><span id="model-summary"></span><div class="actions"><button id="model-reset" class="icon-button" title="重置视角">${icon("rotate-ccw")}</button><button id="model-rotate" class="icon-button" title="切换旋转">${icon("pause")}</button><button id="model-image" class="icon-button" title="导出结构图">${icon("camera")}</button></div></div><div id="model-canvas"></div><div id="model-feedback" aria-live="polite"></div></div></div>` +
      `<section class="section" id="model-result" aria-live="polite"></section>`;
    const showStructure = (summary) => {
      viewer?.dispose();
      viewer = renderStructure($("#model-canvas"), summary);
      $("#model-summary").textContent =
        `${summary.formula} · ${summary.nsites} 原子 · ${number(summary.volume)} Å³`;
    };
    state.cleanups.push(() => viewer?.dispose());
    if (record) showStructure(record.summary);
    bind("#model-reset", "click", () => viewer?.reset());
    bind("#model-rotate", "click", () => viewer?.toggle());
    bind(
      "#model-image",
      "click",
      () => viewer && downloadUrl("model.png", viewer.image()),
    );
    bind("#model-material", "change", (e) => {
      location.hash = "#/modeling/" + e.target.value;
    });
    bind("#model-copper", "click", async () => {
      const copper = await api("/model/build", {
        method: "POST",
        body: {
          name: "铜建模示例",
          cell: defaultCell,
          spacegroup: 225,
          sites: [{ element: "Cu", fractional: [0, 0, 0] }],
          save: true,
        },
      });
      if (alive()) location.hash = "#/modeling/" + copper.material_id;
    });

    const invalidate = () => {
      revision++;
      preview = null;
      request = null;
      saved = false;
      if ($("#model-save")) $("#model-save").disabled = true;
      $("#model-feedback").textContent = "参数已变更，预览待更新";
    };
    const showPreview = (result) => {
      preview = result;
      showStructure(result.summary);
      $("#model-feedback").innerHTML =
        `<span class="tag green">预览</span> ` +
        result.warnings.map(escape).join(" · ");
      $("#model-save").disabled = false;
      $("#model-result").innerHTML = "";
    };
    const controls = () => {
      revision++;
      preview = null;
      saved = false;
      document
        .querySelectorAll("[data-model-tab]")
        .forEach((b) =>
          b.setAttribute("aria-selected", String(b.dataset.modelTab === tab)),
        );
      $("#model-result").innerHTML = "";
      $("#model-feedback").textContent = "";
      if (record) showStructure(record.summary);
      let content = "";
      if (tab === "build") {
        content =
          field(
            "名称",
            '<input id="build-name" value="铜晶体" maxlength="120">',
          ) +
          cellFields(defaultCell) +
          field("空间群编号", input("build-group", 225, 1, 1, 230)) +
          `<div id="build-sites"><div class="model-atom-row"><label>元素<input data-symbol value="Cu" maxlength="2"></label>${[0, 1, 2].map((i) => `<label>${["x", "y", "z"][i]}<input data-coordinate type="number" step="any" value="0"></label>`).join("")}<button class="icon-button" data-remove-site title="移除原子行">${icon("x")}</button></div></div>` +
          button("build-add", "添加不等价原子", "plus");
      } else if (tab === "edit") {
        content =
          field(
            "操作",
            '<select id="edit-operation"><option value="site">替位 / 修改坐标</option><option value="vacancy">删除原子 / 空位</option><option value="insert">添加间隙原子</option></select>',
          ) +
          field(
            "原子编号",
            `<select id="edit-index">${record.summary.sites.map((s, i) => `<option value="${i + 1}">${i + 1} · ${escape(s.element)}</option>`).join("")}</select>`,
          ) +
          `<div id="site-fields">${field("元素", '<input id="site-element" maxlength="2">')}${three("site-", [0, 0, 0])}</div>` +
          `<details><summary>距离 / 键角测量</summary>${field("原子编号（2 或 3 个，以逗号分隔）", '<input id="measure-indices" value="1,2">')}${button("measure-run", "测量", "ruler")}<output id="measure-result"></output></details>`;
      } else if (tab === "cell") {
        content =
          field(
            "操作",
            '<select id="cell-operation"><option value="supercell">整数倍超胞</option><option value="slab">Miller 晶面 / 真空层</option><option value="cell">晶胞参数（保持分数坐标）</option><option value="primitive">标准原胞</option><option value="conventional">标准常规胞</option></select>',
          ) +
          `<div data-cell-mode="supercell">${three("factor-", [2, 2, 2], ["a 倍数", "b 倍数", "c 倍数"])}</div>` +
          `<div data-cell-mode="slab" hidden>${three("miller-", [1, 1, 1], ["h", "k", "l"])}${field("最小层厚 / Å", input("slab-size", 10))}${field("最小真空层 / Å", input("slab-vacuum", 15))}${field("终止面偏移（0 ≤ s < 1）", input("slab-shift", 0))}<div class="notice warning">未弛豫表面；需核对终止面、极性与真空收敛性。</div></div>` +
          `<div data-cell-mode="cell" hidden>${cellFields(record.summary.lattice)}</div>`;
      } else if (tab === "relax") {
        content =
          `<div class="notice">ASE EMT · 固定晶胞 · FIRE</div><div class="notice warning">经验势演示，仅限 Al / Cu / Ag / Au / Ni / Pd / Pt 单元素、最多 128 原子。不能替代 DFT。</div>` +
          field(
            "最大力阈值 / eV·Å⁻¹",
            input("relax-fmax", 0.03, 0.005, 0.005, 0.5),
          ) +
          field("最大步数", input("relax-steps", 80, 1, 1, 150)) +
          button("relax-run", "运行并保存结果", "play", true);
      } else if (tab === "engine") {
        content = '<div id="engine-panel">正在读取引擎配置…</div>';
      } else {
        content =
          field(
            "计算引擎",
            '<select id="input-engine"><option value="vasp">VASP</option><option value="qe">Quantum ESPRESSO</option><option value="lammps">LAMMPS / EAM alloy</option></select>',
          ) +
          field(
            "任务",
            '<select id="input-task"><option value="relax">固定晶胞结构弛豫</option><option value="static">静态能量</option></select>',
          ) +
          `<div id="dft-settings">${three("kmesh-", [4, 4, 4], ["k₁", "k₂", "k₃"])}${field("波函数截断能 / eV", input("input-cutoff", 520, 10, 100, 2000))}</div>` +
          `<div id="eam-settings" hidden>${field("EAM/alloy 势文件名", '<input id="input-potential" placeholder="Cu_u3.eam.alloy">')}</div>` +
          `<div class="notice warning">输入包不含计算引擎或势文件。默认参数未经收敛验证。</div>` +
          button("input-run", "生成输入包", "package", true);
      }
      if (["build", "edit", "cell"].includes(tab))
        content += `<div class="actions">${button("model-preview", "预览模型", "box", true)}${button("model-save", "保存新材料", "save")}</div>`;
      $("#model-controls").innerHTML = content;
      if (tab === "engine")
        jobs.mount(record.id, "engine-panel").catch((e) => toast(e.message));
      if ($("#model-save")) $("#model-save").disabled = true;
      $("#model-controls").oninput = tab === "engine" ? null : invalidate;
      $("#model-controls").onchange = tab === "engine" ? null : invalidate;
      if (tab === "engine") $("#model-feedback").textContent = "";
      if (tab === "build") {
        bind("#build-add", "click", () => {
          if (document.querySelectorAll(".model-atom-row").length >= 64)
            throw new Error("最多 64 个不等价原子");
          const row = $(".model-atom-row").cloneNode(true);
          row.querySelector("[data-symbol]").value = "O";
          row
            .querySelectorAll("[data-coordinate]")
            .forEach((x) => (x.value = "0.5"));
          $("#build-sites").appendChild(row);
          invalidate();
        });
        $("#build-sites").onclick = (e) => {
          const b = e.target.closest("[data-remove-site]");
          if (b && document.querySelectorAll(".model-atom-row").length > 1) {
            b.closest(".model-atom-row").remove();
            invalidate();
          }
        };
      }
      if (tab === "edit") {
        const selectSite = () => {
          const s = record.summary.sites[value("edit-index") - 1];
          $("#site-element").value = s.element;
          s.fractional.forEach((n, i) => ($("#site-" + i).value = n));
        };
        selectSite();
        bind("#edit-index", "change", selectSite);
        bind("#edit-operation", "change", () => {
          $("#site-fields").hidden = $("#edit-operation").value === "vacancy";
          $("#edit-index").disabled = $("#edit-operation").value === "insert";
        });
        bind("#measure-run", "click", async () => {
          const measureRevision = revision;
          const result = await api("/model/measure", {
            method: "POST",
            body: {
              material_id: record.id,
              indices: $("#measure-indices").value.split(",").map(Number),
            },
          });
          if (alive() && revision === measureRevision)
            $("#measure-result").textContent =
              number(result.value, 6) +
              " " +
              result.unit +
              "（周期最小镜像，键角顶点为第二个原子）";
        });
      }
      if (tab === "cell")
        bind("#cell-operation", "change", () =>
          document
            .querySelectorAll("[data-cell-mode]")
            .forEach(
              (el) =>
                (el.hidden =
                  el.dataset.cellMode !== $("#cell-operation").value),
            ),
        );
      if (tab === "inputs")
        bind("#input-engine", "change", () => {
          $("#dft-settings").hidden = $("#input-engine").value === "lammps";
          $("#eam-settings").hidden = $("#input-engine").value !== "lammps";
        });
      bind("#model-preview", "click", async () => {
        const stamp = revision;
        let payload;
        if (tab === "build") {
          endpoint = "/model/build";
          payload = {
            name: $("#build-name").value,
            cell: cellValue(),
            spacegroup: value("build-group"),
            sites: [...document.querySelectorAll(".model-atom-row")].map(
              (row) => ({
                element: row.querySelector("[data-symbol]").value.trim(),
                fractional: [...row.querySelectorAll("[data-coordinate]")].map(
                  (x) => Number(x.value),
                ),
              }),
            ),
          };
        } else {
          endpoint = "/model/edit";
          payload = {
            material_id: record.id,
            operation: $(tab === "edit" ? "#edit-operation" : "#cell-operation")
              .value,
          };
          if (tab === "edit") {
            payload.site_index = value("edit-index");
            if (payload.operation !== "vacancy")
              payload.site = {
                element: $("#site-element").value.trim(),
                fractional: triple("site-"),
              };
          } else if (payload.operation === "cell") payload.cell = cellValue();
          else if (payload.operation === "supercell")
            payload.factors = triple("factor-");
          else if (payload.operation === "slab")
            Object.assign(payload, {
              miller: triple("miller-"),
              slab_size: value("slab-size"),
              vacuum: value("slab-vacuum"),
              shift: value("slab-shift"),
            });
        }
        const result = await api(endpoint, { method: "POST", body: payload });
        if (alive() && stamp === revision) {
          request = payload;
          showPreview(result);
        }
      });
      bind("#model-save", "click", async () => {
        if (!preview || saved) return;
        const stamp = revision;
        const result = await api(endpoint, {
          method: "POST",
          body: { ...request, save: true },
        });
        if (!alive()) return;
        toast("已保存新材料和来源记录");
        if (stamp !== revision) return;
        saved = true;
        $("#model-save").setAttribute("data-managed-busy", "");
        $("#model-save").disabled = true;
        renderRun(result, "model-result");
      });
      bind("#relax-run", "click", async () => {
        if (working) return;
        working = true;
        const stamp = revision;
        $("#model-feedback").textContent = "正在弛豫，结果将自动保存…";
        try {
          const result = await api("/model/relax", {
            method: "POST",
            body: {
              material_id: record.id,
              fmax: value("relax-fmax"),
              steps: value("relax-steps"),
            },
          });
          if (alive() && stamp === revision) {
            showStructure(result.summary);
            renderRun(result, "model-result");
            $("#model-feedback").textContent = result.optimization.converged
              ? "已收敛并保存"
              : "未收敛，末步结构与记录已保存";
          }
        } finally {
          working = false;
        }
      });
      bind("#input-run", "click", async () => {
        const stamp = revision;
        const result = await api("/model/inputs", {
          method: "POST",
          body: {
            material_id: record.id,
            engine: $("#input-engine").value,
            task: $("#input-task").value,
            kmesh: triple("kmesh-"),
            cutoff_ev: value("input-cutoff"),
            potential: $("#input-potential").value,
          },
        });
        if (alive() && stamp === revision) renderRun(result, "model-result");
      });
      window.lucide?.createIcons();
    };
    bind("[data-model-tab]", "click", (e, el) => {
      tab = el.dataset.modelTab;
      controls();
    });
    controls();
    if (!record) {
      const stamp = revision;
      const payload = {
        name: "铜晶体",
        cell: defaultCell,
        spacegroup: 225,
        sites: [{ element: "Cu", fractional: [0, 0, 0] }],
      };
      const result = await api("/model/build", {
        method: "POST",
        body: payload,
      });
      if (alive() && stamp === revision) {
        endpoint = "/model/build";
        request = payload;
        showPreview(result);
      }
    }
  }
  return { page, renderRun };
}
