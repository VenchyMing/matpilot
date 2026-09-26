export function createJobPanel(ui) {
  const {
    $,
    api,
    state,
    field,
    button,
    bind,
    escape,
    number,
    table,
    downloadUrl,
    setupChart,
    toast,
  } = ui;
  const labels = {
    queued: "排队中",
    running: "运行中",
    completed: "计算完成",
    unconverged: "未收敛",
    failed: "执行失败",
    cancelled: "已取消",
    timeout: "超时",
    interrupted: "服务中断",
  };
  let watcher = 0;
  function show(result, target) {
    const host = $("#" + target);
    if (!host) return;
    const generation = state.generation;
    const token = ++watcher;
    let chart;
    state.cleanups.push(() => chart?.destroy());
    const render = (r) => {
      if (
        !host.isConnected ||
        token !== watcher ||
        state.generation !== generation
      )
        return;
      chart?.destroy();
      host.innerHTML = `<div class="section-header"><h2>LAMMPS · ${escape(r.formula)}</h2><span class="tag ${r.status === "completed" ? "green" : "amber"}">${labels[r.status] || escape(r.status)}</span></div>
        <p role="status">${escape(r.diagnostic)}</p>
        <div class="actions">${["running", "queued"].includes(r.status) ? button("job-cancel", "停止任务", "square") : button("job-archive", "下载计算档案", "download")}
        ${r.structure ? button("job-save", r.saved_material_id ? "查看回读结构" : "保存回读结构", "save", true) : ""}
        <a href="#/analyses/${r.analysis_id}">任务记录</a></div>
        ${r.engine_version ? `<p>${escape(r.engine_version)} · ${number(r.elapsed_seconds, 2)} s</p>` : ""}
        ${
          r.trajectory?.length
            ? `<div class="chart-area"><canvas id="job-energy"></canvas></div>` +
              table(
                ["步数", "能量 / eV", "力二范数 / eV·Å⁻¹"],
                r.trajectory
                  .slice(-5)
                  .map((p) => [
                    p.step,
                    number(p.energy_ev, 8),
                    number(p.force_norm, 8),
                  ]),
              )
            : ""
        }
        <details ${r.status === "failed" ? "open" : ""}><summary>引擎日志</summary><pre style="max-height:360px;overflow:auto">${escape(r.log || "等待引擎输出")}</pre></details>`;
      if (r.trajectory?.length)
        chart = setupChart("job-energy", "line", {
          labels: r.trajectory.map((p) => p.step),
          datasets: [
            {
              label: "Energy / eV",
              data: r.trajectory.map((p) => p.energy_ev),
              borderColor: "#087f6a",
              pointRadius: 1,
            },
          ],
        });
      bind("#job-cancel", "click", async () => {
        await api(`/jobs/${r.analysis_id}/cancel`, { method: "POST" });
        toast("停止请求已提交");
      });
      bind("#job-archive", "click", () =>
        downloadUrl(
          r.analysis_id + ".zip",
          `/api/jobs/${r.analysis_id}/archive.zip`,
        ),
      );
      bind("#job-save", "click", async () => {
        const data = await api(`/jobs/${r.analysis_id}/save`, {
          method: "POST",
        });
        state.materials = (await api("/materials?limit=500")).items;
        if (host.isConnected) location.hash = "#/structure/" + data.material_id;
      });
      const status = document.querySelector(`[data-job-id="${r.analysis_id}"]`);
      if (status) status.textContent = labels[r.status] || r.status;
      window.lucide?.createIcons();
      if (["running", "queued"].includes(r.status))
        setTimeout(async () => {
          if (
            !host.isConnected ||
            token !== watcher ||
            state.generation !== generation
          )
            return;
          try {
            render(await api("/jobs/" + r.analysis_id));
          } catch (err) {
            if (host.isConnected) host.textContent = err.message;
          }
        }, 1200);
    };
    render(result);
  }

  async function mount(materialId, target) {
    const host = $("#" + target);
    const engine = await api("/engine");
    if (!host?.isConnected) return;
    host.innerHTML = `<div class="notice warning">固定晶胞 · 周期边界 · EAM/alloy。势函数必须适用于全部元素；计算成功不等于模型适用。</div>
      <details ${engine.available ? "" : "open"}><summary>本机引擎 ${engine.available ? "已配置" : "未配置"}</summary>
      ${field("LAMMPS 可执行文件完整路径", `<input id="engine-path" value="${escape(engine.executable)}">`)}${button("engine-save", "保存引擎路径", "save")}</details>
      ${field("任务", '<select id="job-task"><option value="relax">固定晶胞能量最小化</option><option value="static">静态能量</option></select>')}
      ${field("setfl / EAM-alloy 势文件", '<input id="job-potential" type="file" accept=".alloy,.eam,.txt">')}
      ${field("势函数来源 / 文献", '<input id="job-reference" maxlength="1000" placeholder="DOI 或来源网址">')}
      ${field("全局力二范数阈值 / eV·Å⁻¹", '<input id="job-ftol" type="number" value="0.001" min="0.00000001" max="1" step="any">')}
      ${field("最大迭代次数", '<input id="job-steps" type="number" value="500" min="1" max="3000">')}
      ${field("时间上限 / s", '<input id="job-timeout" type="number" value="60" min="5" max="300">')}
      ${button("job-run", "运行 LAMMPS", "play", true)}
      <details open><summary>最近任务</summary><div id="job-recent"></div></details>`;
    const list = async () => {
      const rows = await api("/jobs");
      if (!host.isConnected) return;
      $("#job-recent").innerHTML = rows.length
        ? rows
            .map(
              (r) =>
                `<p><a href="#/analyses/${r.id}">${escape(r.name)} · <span data-job-id="${r.id}">${labels[r.status] || escape(r.status)}</span></a></p>`,
            )
            .join("")
        : '<p class="muted">尚无任务</p>';
    };
    await list();
    bind("#engine-save", "click", async () => {
      await api("/engine", {
        method: "POST",
        body: { executable: $("#engine-path").value },
      });
      toast("引擎路径已保存");
    });
    bind("#job-task", "change", () => {
      $("#job-ftol").disabled = $("#job-steps").disabled =
        $("#job-task").value === "static";
    });
    bind("#job-run", "click", async () => {
      const file = $("#job-potential").files[0];
      if (!file || file.size > 8000000)
        throw new Error("请选择不超过 8 MB 的 EAM/alloy 势文件");
      const body = {
        idempotency_key: crypto.randomUUID(),
        material_id: materialId,
        task: $("#job-task").value,
        potential_name: file.name,
        potential_reference: $("#job-reference").value.trim(),
        ftol: Number($("#job-ftol").value),
        steps: Number($("#job-steps").value),
        timeout: Number($("#job-timeout").value),
        potential_text: await file.text(),
      };
      const job = await api("/jobs", { method: "POST", body });
      if (host.isConnected) {
        show(job, "model-result");
        await list();
      }
    });
    window.lucide?.createIcons();
  }
  return { show, mount };
}
