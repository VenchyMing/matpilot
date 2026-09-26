export function createResearchPages(ui) {
  const {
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
    bind,
    toast,
    setupChart,
    downloadUrl,
    downloadJson,
    exportRows,
    workflowBar,
  } = ui;

  function plotExports(id) {
    return `<div class="export-toolbar">
      <label>宽 / mm<input id="figure-width" type="number" min="80" max="300" value="180"></label>
      <label>高 / mm<input id="figure-height" type="number" min="60" max="250" value="110"></label>
      <label>字号 / pt<input id="figure-font" type="number" min="6" max="20" value="10"></label>
      <label>DPI<select id="figure-dpi"><option>300</option><option>600</option><option>150</option></select></label>
      <button data-figure="png" data-analysis="${id}">${icon("image-down")}PNG</button>
      <button data-figure="svg" data-analysis="${id}">${icon("download")}SVG</button>
    </div>`;
  }

  function bindExports() {
    bind("[data-figure]", "click", async (e, element) => {
      const params = new URLSearchParams({
        fmt: element.dataset.figure,
        width: $("#figure-width").value,
        height: $("#figure-height").value,
        font_size: $("#figure-font").value,
        dpi: $("#figure-dpi").value,
      });
      await downloadUrl(
        `matpilot-${element.dataset.analysis}.${element.dataset.figure}`,
        `/api/analyses/${element.dataset.analysis}/figure?${params}`,
      );
    });
  }

  function drawXrd(result, target = "xrd-result") {
    if (result.fit) return drawFit(result, target);
    const experiment = result.experiment;
    const label =
      experiment?.source === "synthetic"
        ? "合成对比谱 · 非实测"
        : "实测谱 · 归一化";
    document.getElementById(target).innerHTML = `
      <div class="section-header"><h2>${escape(result.formula || "")} 衍射图谱</h2>
        <span class="tag green">${result.peaks.length} 个衍射峰</span></div>
      ${experiment ? `<div class="comparison-source"><span class="tag ${experiment.source === "synthetic" ? "amber" : "blue"}">${label}</span>${escape(experiment.name)}</div>` : ""}
      <div class="chart-area"><canvas id="xrd-chart"></canvas></div>
      ${result.analysis_id ? plotExports(result.analysis_id) : ""}
      <details class="peak-details"><summary>衍射峰表 / hkl (${result.peaks.length})</summary>
      ${table(
        ["2θ / °", "相对强度", "d / Å", "hkl"],
        result.peaks.map((p) => [
          number(p.two_theta, 4),
          number(p.intensity, 2),
          number(p.d_spacing, 5),
          escape(p.hkl),
        ]),
      )}</details>`;
    const sticks = result.peaks.flatMap((p) => [
      { x: p.two_theta, y: 0 },
      { x: p.two_theta, y: p.intensity },
      { x: p.two_theta, y: null },
    ]);
    const datasets = [
      {
        label: "模拟谱",
        data: result.profile
          ? result.profile.x.map((x, i) => ({ x, y: result.profile.y[i] }))
          : sticks,
        borderColor: "#087f6a",
        borderWidth: 1.5,
        pointRadius: 0,
      },
    ];
    if (experiment)
      datasets.push({
        label,
        data: experiment.x.map((x, i) => ({ x, y: experiment.normalized[i] })),
        borderColor: "#b35838",
        borderWidth: 1.2,
        pointRadius: 0,
      });
    datasets.push({
      label: "hkl",
      data: result.peaks.map((p) => ({
        x: p.two_theta,
        y: p.intensity,
        hkl: p.hkl,
      })),
      showLine: false,
      pointRadius: 3,
      pointStyle: "triangle",
      backgroundColor: "#426c9a",
      borderColor: "#426c9a",
    });
    const chart = setupChart(
      "xrd-chart",
      "line",
      { datasets },
      {
        plugins: {
          legend: { display: true, labels: { boxWidth: 14 } },
          tooltip: {
            callbacks: {
              label: (ctx) =>
                ctx.raw.hkl || `${ctx.dataset.label}: ${number(ctx.parsed.y)}`,
            },
          },
        },
        scales: {
          x: {
            type: "linear",
            min: result.range[0],
            max: result.range[1],
            title: { display: true, text: "2θ (°)" },
          },
          y: { min: 0, max: 115, title: { display: true, text: "相对强度" } },
        },
      },
    );
    bindExports();
    return chart;
  }

  function drawFit(result, target) {
    const fit = result.fit;
    document.getElementById(target).innerHTML =
      `<div class="section-header"><h2>${escape(result.formula)} 轮廓拟合</h2><span class="tag ${fit.converged ? "green" : "amber"}">${fit.converged ? "优化器收敛" : "未收敛"}</span></div>
      <p>${result.experiment.source === "synthetic" ? "合成对比谱 · 非实测" : "导入实测谱"} · ${escape(result.experiment.name)} · ${escape(fit.shape)}</p>
      <div class="measurement-metrics">${[
        ["零点偏移 / °", fit.zero_shift_deg],
        ["FWHM / °", fit.fwhm_deg],
        ["Lorentz 比例", fit.lorentz_fraction],
        ["Rp / %", fit.rp_percent],
        ["Rwp（等权）/ %", fit.rwp_equal_weight_percent],
        ["RMSE", fit.rmse],
      ]
        .map(
          ([k, v]) =>
            `<div><span>${k}</span><strong>${number(v, 4)}</strong></div>`,
        )
        .join("")}</div>
      <div class="chart-area"><canvas id="xrd-chart"></canvas></div><div class="chart-area" style="height:180px"><canvas id="xrd-residual"></canvas></div>
      ${plotExports(result.analysis_id)}${button("fit-csv", "导出拟合与残差", "download")}
      ${fit.warnings.map((w) => `<p class="notice warning">${escape(w)}</p>`).join("")}`;
    const series = (label, values, color) => ({
      label,
      data: fit.x.map((x, i) => ({ x, y: values[i] })),
      borderColor: color,
      borderWidth: 1.2,
      pointRadius: 0,
    });
    const options = {
      plugins: { legend: { display: true } },
      scales: {
        x: {
          type: "linear",
          min: fit.x[0],
          max: fit.x.at(-1),
          title: { display: true, text: "2θ (°)" },
        },
        y: { title: { display: true, text: "原始强度单位" } },
      },
    };
    const chart = setupChart(
      "xrd-chart",
      "line",
      {
        datasets: [
          series("观测", fit.observed, "#b35838"),
          series("拟合", fit.calculated, "#087f6a"),
          series("背景", fit.background, "#667788"),
        ],
      },
      options,
    );
    const residual = setupChart(
      "xrd-residual",
      "line",
      { datasets: [series("观测 − 拟合", fit.residual, "#426c9a")] },
      options,
    );
    bindExports();
    bind("#fit-csv", "click", () =>
      exportRows(
        "xrd-fit.csv",
        ["two_theta_deg", "observed", "calculated", "background", "residual"],
        fit.x.map((x, i) => [
          x,
          fit.observed[i],
          fit.calculated[i],
          fit.background[i],
          fit.residual[i],
        ]),
      ),
    );
    return {
      destroy() {
        chart.destroy();
        residual.destroy();
      },
    };
  }

  async function xrdPage(id) {
    const generation = state.generation;
    if (!state.materials.length) {
      main.innerHTML =
        header("XRD 模拟与对比") + empty("还没有可计算的晶体结构");
      return;
    }
    const chosen = id || state.activeMaterial || state.materials[0].id;
    state.activeMaterial = chosen;
    const analysisId = new URLSearchParams(
      location.hash.split("?")[1] || "",
    ).get("analysis");
    let saved = analysisId ? await api("/analyses/" + analysisId) : null;
    if (state.generation !== generation) return;
    if (saved && (saved.kind !== "XRD" || saved.material_id !== chosen))
      throw new Error("分析记录与当前材料不匹配");
    let result,
      chart,
      experimentText = saved?.parameters.experiment_text || "",
      experimentName = saved?.parameters.experiment_name || "",
      experimentSource = saved?.parameters.experiment_source || "measured";
    main.innerHTML =
      header(
        "XRD 模拟与对比",
        "粉末衍射 / 高斯仪器展宽",
        button("xrd-to-spectrum", "送入光谱分析", "activity") +
          button("xrd-export", "导出峰表", "download"),
      ) +
      workflowBar(chosen, "xrd") +
      `<div class="grid-tool">
      ${section(
        "模拟与对比参数",
        field("材料", materialSelect("material", chosen)) +
          field(
            "辐射源",
            `<select id="wavelength"><option>CuKa</option><option>CuKa1</option><option>CuKa2</option><option>MoKa</option><option>CoKa</option><option value="custom">自定义波长</option></select>`,
          ) +
          `<div id="custom-wave" hidden>${field("波长 / Å", '<input id="wave-number" type="number" min="0.3" max="3" step="0.00001" value="1.54056">')}</div>
        <div class="field-row">${field("起始 2θ / °", '<input id="xrd-low" type="number" min="1" max="149" step="any" value="10">')}
        ${field("终止 2θ / °", '<input id="xrd-high" type="number" min="2" max="150" step="any" value="90">')}</div>` +
          field(
            "仪器 FWHM / °",
            '<input id="xrd-fwhm" type="number" min="0.02" max="3" step="0.01" value="0.15">',
          ) +
          field(
            "对比谱 CSV：2θ / °，强度",
            '<input id="xrd-experiment" type="file" accept=".csv,.txt">',
          ) +
          `<div id="experiment-name" class="subline"></div><div class="actions compact-actions">${button("experiment-clear", "移除对比谱", "x")}</div>` +
          button("xrd-run", "计算并保存", "play", true) +
          '<p class="subline">恒定高斯展宽；叠图不构成物相鉴定。</p>' +
          `<details open><summary>单相轮廓拟合</summary>
          ${field("峰形", '<select id="fit-shape"><option value="pseudo_voigt">pseudo-Voigt</option><option value="gaussian">Gaussian</option><option value="lorentzian">Lorentzian</option></select>')}
          ${field("背景", '<select id="fit-background"><option value="linear">线性</option><option value="constant">常数</option></select>')}
          ${field("初始偏移 / °", '<input id="fit-shift" type="number" value="0" step="0.01">')}
          ${field("偏移边界 ±°", '<input id="fit-bound" type="number" value="0.5" min="0.01" max="2" step="0.1">')}
          ${field("初始 FWHM / °", '<input id="fit-width" type="number" value="0.2" min="0.02" max="3" step="0.01">')}
          <label><input id="fit-confirm" type="checkbox">已确认对比谱波长一致，横轴为 2θ（度）</label>
          ${button("xrd-fit", "拟合并保存新记录", "chart-spline", true)}</details>`,
      )}
      <section class="section"><div id="xrd-status" role="status"></div><div id="xrd-result">
        <div class="empty"><div>尚未生成当前材料的衍射谱</div><button id="xrd-first-run" class="primary">${icon("play")}计算衍射谱</button></div></div></section></div>`;
    function invalidate() {
      if (result)
        $("#xrd-status").innerHTML =
          '<div class="notice warning">参数或对比谱已变更，下面保留上次结果。重新计算后可导出。</div>';
      $("#xrd-export").disabled = true;
      $("#xrd-to-spectrum").disabled = true;
      $("#xrd-fit").disabled = true;
      if ($("#fit-csv")) $("#fit-csv").disabled = true;
      document
        .querySelectorAll("[data-figure]")
        .forEach((el) => (el.disabled = true));
    }
    const refreshExperiment = () => {
      $("#experiment-name").textContent = experimentText
        ? `${experimentSource === "synthetic" ? "合成 · 非实测：" : "实测："}${experimentName}`
        : "未选择对比谱";
      $("#experiment-clear").disabled = !experimentText;
    };
    function show(data) {
      result = data;
      chart?.destroy();
      chart = drawXrd(result);
      $("#xrd-status").innerHTML =
        `<div class="result-status">${icon("check")}已保存 <a href="#/analyses/${result.analysis_id}">${result.analysis_id}</a></div>`;
      $("#xrd-export").disabled = false;
      $("#xrd-to-spectrum").disabled = false;
      $("#xrd-fit").disabled = !result.experiment;
      window.lucide?.createIcons();
    }
    invalidate();
    if (saved) {
      const p = saved.parameters;
      $("#wavelength").value =
        typeof p.wavelength === "number" ? "custom" : p.wavelength;
      if (typeof p.wavelength === "number")
        $("#wave-number").value = p.wavelength;
      $("#custom-wave").hidden = $("#wavelength").value !== "custom";
      $("#xrd-low").value = p.low;
      $("#xrd-high").value = p.high;
      $("#xrd-fwhm").value = p.fwhm || 0.15;
      show({ ...saved.result, analysis_id: saved.id });
    }
    refreshExperiment();
    bind("#xrd-fit", "click", async () => {
      const sourceId = result.analysis_id;
      const controls = [
        ...document.querySelectorAll(
          ".grid-tool input, .grid-tool select, .grid-tool button",
        ),
      ];
      const disabled = controls.map((el) => el.disabled);
      controls.forEach((el) => (el.disabled = true));
      try {
        const data = await api(`/analyses/${sourceId}/xrd-fit`, {
          method: "POST",
          body: {
            shape: $("#fit-shape").value,
            background: $("#fit-background").value,
            initial_shift: Number($("#fit-shift").value),
            max_shift: Number($("#fit-bound").value),
            initial_fwhm: Number($("#fit-width").value),
            wavelength_confirmed: $("#fit-confirm").checked,
          },
        });
        if (state.generation !== generation) return;
        show(data);
        history.replaceState(
          null,
          "",
          `#/xrd/${chosen}?analysis=${data.analysis_id}`,
        );
      } finally {
        controls.forEach((el, i) => (el.disabled = disabled[i]));
      }
    });
    bind("#wavelength", "change", () => {
      $("#custom-wave").hidden = $("#wavelength").value !== "custom";
    });
    bind(
      "#wavelength, #wave-number, #xrd-low, #xrd-high, #xrd-fwhm",
      "input",
      invalidate,
    );
    bind("#material", "change", (e) => {
      state.activeMaterial = e.target.value;
      location.hash = "#/xrd/" + e.target.value;
    });
    bind("#xrd-experiment", "change", async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      if (file.size > 2000000) throw new Error("对比谱文件不能超过 2 MB");
      experimentText = await file.text();
      experimentName = file.name.slice(0, 120);
      experimentSource = "measured";
      refreshExperiment();
      invalidate();
    });
    bind("#experiment-clear", "click", () => {
      experimentText = "";
      experimentName = "";
      $("#xrd-experiment").value = "";
      refreshExperiment();
      invalidate();
    });
    let running = false;
    async function run() {
      if (running) return;
      running = true;
      $("#xrd-run").disabled = true;
      invalidate();
      $("#xrd-status").textContent = "正在计算衍射谱…";
      const controls = [
        ...main.querySelectorAll("input, select, #experiment-clear"),
      ];
      controls.forEach((el) => (el.disabled = true));
      try {
        const data = await api("/xrd", {
          method: "POST",
          body: {
            material_id: chosen,
            wavelength:
              $("#wavelength").value === "custom"
                ? Number($("#wave-number").value)
                : $("#wavelength").value,
            low: Number($("#xrd-low").value),
            high: Number($("#xrd-high").value),
            fwhm: Number($("#xrd-fwhm").value),
            experiment_text: experimentText,
            experiment_name: experimentName,
            experiment_source: experimentSource,
          },
        });
        if (state.generation !== generation) return;
        show(data);
        history.replaceState(
          null,
          "",
          `#/xrd/${chosen}?analysis=${data.analysis_id}`,
        );
      } catch (error) {
        if (state.generation === generation)
          $("#xrd-status").textContent = error.message;
        throw error;
      } finally {
        running = false;
        controls.forEach((el) => (el.disabled = false));
        if (state.generation === generation) {
          $("#xrd-run").disabled = false;
          refreshExperiment();
        }
      }
    }
    bind("#xrd-run, #xrd-first-run", "click", run);
    bind("#xrd-export", "click", () =>
      exportRows(
        "xrd-peaks.csv",
        ["two_theta_deg", "relative_intensity", "d_angstrom", "hkl"],
        result.peaks.map((p) => [p.two_theta, p.intensity, p.d_spacing, p.hkl]),
      ),
    );
    bind("#xrd-to-spectrum", "click", () => {
      const curve = result.experiment || {
        x: result.profile.x,
        raw: result.profile.y,
      };
      state.spectrumTransfer = {
        text:
          "x,y\n" + curve.x.map((x, i) => `${x},${curve.raw[i]}`).join("\n"),
        name: result.experiment ? experimentName : `${result.formula} 模拟 XRD`,
        parent_analysis_id: result.analysis_id,
      };
      location.hash = "#/spectra";
    });
  }

  function drawMechanical(result, target = "mechanical-result") {
    document.getElementById(target).innerHTML =
      `<div class="section-header"><h2>拉伸结果</h2><span class="tag ${result.source_kind === "synthetic" ? "amber" : "blue"}">${result.source_kind === "synthetic" ? "合成示例 · 非实测" : "导入试验数据"}</span></div>` +
      `<div class="measurement-metrics">${[
        ["弹性模量 / GPa", number(result.modulus_gpa, 3)],
        [
          "偏移屈服 / MPa",
          result.yield_point
            ? number(result.yield_point.stress_mpa, 2)
            : "未找到交点",
        ],
        ["抗拉强度 / MPa", number(result.uts_mpa, 2)],
        ["末端工程应变 / %", number(result.last_strain_percent, 3)],
      ]
        .map(([k, v]) => `<div><span>${k}</span><strong>${v}</strong></div>`)
        .join("")}</div>
      <div class="chart-area"><canvas id="mechanical-chart"></canvas></div>
      <div class="subline">弹性区间：${result.elastic_interval.map((v) => number(v * 100, 4)).join(" – ")} % · R² ${number(result.elastic_r_squared, 6)} · 偏移 ${number(result.offset * 100, 3)} %</div>
      ${result.analysis_id ? plotExports(result.analysis_id) : ""}
      ${result.warnings.map((w) => `<p class="notice warning">${escape(w)}</p>`).join("")}`;
    const chart = setupChart(
      "mechanical-chart",
      "line",
      {
        datasets: [
          {
            label: "工程应力",
            data: result.x.map((x, i) => ({ x: x * 100, y: result.raw[i] })),
            borderColor: "#087f6a",
            pointRadius: 0,
            borderWidth: 1.5,
          },
          {
            label: "偏移线",
            data: result.x
              .map((x, i) => ({ x: x * 100, y: result.offset_line[i] }))
              .filter((p) => p.y >= 0 && p.y <= result.uts_mpa * 1.1),
            borderColor: "#b35838",
            borderDash: [5, 3],
            pointRadius: 0,
            borderWidth: 1.2,
          },
          ...(result.yield_point
            ? [
                {
                  label: "屈服交点",
                  data: [
                    {
                      x: result.yield_point.strain * 100,
                      y: result.yield_point.stress_mpa,
                    },
                  ],
                  pointRadius: 5,
                  backgroundColor: "#426c9a",
                  showLine: false,
                },
              ]
            : []),
        ],
      },
      {
        plugins: { legend: { display: true } },
        scales: {
          x: { type: "linear", title: { display: true, text: "工程应变 (%)" } },
          y: {
            beginAtZero: true,
            title: { display: true, text: "工程应力 (MPa)" },
          },
        },
      },
    );
    bindExports();
    return chart;
  }

  async function mechanicalPage() {
    const generation = state.generation;
    main.innerHTML =
      header(
        "力学性能分析",
        "单调拉伸 / 工程应力应变",
        button("mechanical-export", "导出分析记录", "download"),
      ) +
      `<div class="grid-tool">` +
      section(
        "数据与拟合区间",
        field(
          "试验文件：应变，应力 MPa",
          '<input id="mechanical-file" type="file" accept=".csv,.txt">',
        ) +
          button("mechanical-demo", "运行合成拉伸示例", "flask-conical") +
          '<p id="mechanical-source" class="subline">未选择试验数据</p>' +
          field(
            "记录名称",
            '<input id="mechanical-name" value="拉伸试验" maxlength="120">',
          ) +
          field(
            "关联材料",
            '<select id="mechanical-material"><option value="">独立试验</option>' +
              state.materials
                .map(
                  (m) =>
                    `<option value="${m.id}">${escape(m.formula + " / " + m.name)}</option>`,
                )
                .join("") +
              "</select>",
          ) +
          field(
            "文件应变单位",
            '<select id="strain-unit"><option value="fraction">无量纲小数 (0.01 = 1%)</option><option value="percent">百分数 (1 = 1%)</option></select>',
          ) +
          `<div class="field-row">${field("弹性起点 / %", '<input id="elastic-low" type="number" step="0.01" value="0.02" min="0">')}${field("弹性终点 / %", '<input id="elastic-high" type="number" step="0.01" value="0.15" min="0">')}</div>` +
          field(
            "屈服偏移 / %",
            '<input id="yield-offset" type="number" step="0.01" value="0.2" min="0.001" max="5">',
          ) +
          button("mechanical-run", "分析并保存", "play", true),
      ) +
      '<section class="section"><div id="mechanical-status" role="status"></div><div id="mechanical-result"><div class="empty">尚未载入应力应变曲线</div></div></section></div>';
    let text = "",
      sourceName = "",
      sourceKind = "measured",
      result,
      chart;
    $("#mechanical-export").disabled = true;
    const invalidate = () => {
      $("#mechanical-export").disabled = true;
      document
        .querySelectorAll("[data-figure]")
        .forEach((el) => (el.disabled = true));
      if (result)
        $("#mechanical-status").textContent = "参数已变更，请重新分析。";
    };
    bind("#mechanical-file", "change", async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      if (file.size > 2000000) throw new Error("文件不能超过 2 MB");
      text = await file.text();
      sourceName = file.name.slice(0, 120);
      sourceKind = "measured";
      $("#mechanical-name").value = sourceName;
      $("#mechanical-source").textContent = sourceName;
      invalidate();
    });
    bind(
      "#strain-unit, #elastic-low, #elastic-high, #yield-offset, #mechanical-material, #mechanical-name",
      "input",
      invalidate,
    );
    let running = false;
    async function run() {
      if (running) return;
      if (!text) throw new Error("请先导入试验数据或运行示例");
      running = true;
      invalidate();
      const controls = [
        ...main.querySelectorAll(
          "input,select,#mechanical-demo,#mechanical-run",
        ),
      ];
      controls.forEach((el) => (el.disabled = true));
      try {
        const data = await api("/mechanical", {
          method: "POST",
          body: {
            text,
            name: $("#mechanical-name").value,
            strain_unit: $("#strain-unit").value,
            elastic_low: Number($("#elastic-low").value) / 100,
            elastic_high: Number($("#elastic-high").value) / 100,
            offset: Number($("#yield-offset").value) / 100,
            material_id: $("#mechanical-material").value || null,
            source_name: sourceName,
            source_kind: sourceKind,
          },
        });
        if (state.generation !== generation) return;
        result = data;
        chart?.destroy();
        chart = drawMechanical(result);
        $("#mechanical-export").disabled = false;
        $("#mechanical-status").innerHTML =
          `<div class="result-status">已保存 <a href="#/analyses/${result.analysis_id}">${result.analysis_id}</a></div>`;
      } finally {
        running = false;
        controls.forEach((el) => (el.disabled = false));
      }
    }
    bind("#mechanical-demo", "click", async () => {
      text = (await api("/examples/tensile")).text;
      sourceKind = "synthetic";
      sourceName = "synthetic-tensile.csv";
      $("#mechanical-name").value = "合成拉伸示例";
      $("#mechanical-source").textContent = "合成示例 · 非实测";
      $("#strain-unit").value = "fraction";
      $("#elastic-low").value = "0.02";
      $("#elastic-high").value = "0.15";
      $("#yield-offset").value = "0.2";
      await run();
    });
    bind("#mechanical-run", "click", run);
    bind("#mechanical-export", "click", () =>
      downloadJson("tensile-analysis.json", result),
    );
  }
  return { xrdPage, drawXrd, mechanicalPage, drawMechanical };
}
