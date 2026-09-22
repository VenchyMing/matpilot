export function createImportPage(ui) {
  const {
    $,
    main,
    state,
    api,
    header,
    section,
    field,
    button,
    icon,
    escape,
    table,
    projectSelect,
    number,
    bind,
    toast,
  } = ui;
  return async function importPage() {
    const generation = state.generation;
    main.innerHTML =
      header("批量导入材料", "CIF · POSCAR / CONTCAR · vasprun.xml") +
      section(
        "文件队列",
        `<div class="dropzone" id="dropzone">
        ${icon("files")}<strong>结构文件</strong><div class="subline">单个文件 ≤ 25 MB · 每批最多 100 个</div>
        <input type="file" id="file" multiple aria-label="选择结构文件">
        <div class="actions compact-actions">${button("choose-folder", "选择文件夹", "folder-open")}${button("queue-clear", "清空队列", "x")}</div>
        <input id="folder-files" type="file" webkitdirectory multiple hidden>
      </div><div class="field-row">
        ${field("研究项目", projectSelect())}${field("标签，英文逗号分隔", '<input id="import-tags" maxlength="1000">')}
      </div><div class="field-row">${field("文件格式", '<select id="file-format"><option value="auto">自动识别</option><option value="cif">CIF</option><option value="poscar">POSCAR / CONTCAR</option><option value="vasprun">vasprun.xml</option></select>')}
        ${field("材料名称（仅单文件时生效）", '<input id="import-name" maxlength="120" placeholder="批量使用文件名">')}
      </div><div class="actions">${button("preview", "校验全部文件", "scan")}${button("import-save", "导入已通过文件", "database", true)}</div>
      <p id="queue-status" role="status" class="subline">尚未选择文件</p><div id="preview-result"></div>`,
      ) +
      '<p class="subline">校验包括解析、占位有序性、坐标有效性、重叠原子和空间群计算；不替代完整 checkCIF 审核。</p>';
    let queue = [],
      busy = false;
    $("#preview").setAttribute("data-managed-busy", "");
    $("#import-save").setAttribute("data-managed-busy", "");
    function render() {
      const passed = queue.filter((q) => q.status === "ready").length;
      const imported = queue.filter((q) => q.status === "imported").length;
      $("#queue-status").textContent =
        `共 ${queue.length} 个文件 · 待导入 ${passed} · 已导入 ${imported} · 错误 ${queue.filter((q) => q.status === "error").length}`;
      $("#preview").disabled =
        busy || !queue.some((q) => q.status !== "imported");
      $("#import-save").disabled = busy || !passed;
      $("#preview-result").innerHTML = queue.length
        ? table(
            ["文件", "状态", "校验结果", "操作"],
            queue.map((q, i) => [
              `${escape(q.file.webkitRelativePath || q.file.name)}<div class="subline">${number(q.file.size / 1024, 1)} KB</div>`,
              `<span class="tag ${q.status === "error" ? "amber" : q.status === "imported" ? "green" : "blue"}">${{ new: "待校验", checking: "校验中", ready: "已通过", saving: "导入中", imported: "已导入", error: "未通过" }[q.status]}</span>`,
              q.error
                ? escape(q.error)
                : q.parsed
                  ? `${escape(q.parsed.summary.formula)} · ${q.parsed.summary.nsites} 原子 · ${escape(q.parsed.summary.spacegroup)}${q.parsed.warnings.length ? `<details><summary>${q.parsed.warnings.length} 条警告</summary>${q.parsed.warnings.map(escape).join("<br>")}</details>` : ""}`
                  : "",
              q.id
                ? `<a href="#/structure/${q.id}">查看结构</a> · <a href="#/xrd/${q.id}">XRD</a>`
                : `<button class="icon-button" data-remove="${i}" title="从队列移除" ${busy ? "disabled" : ""}>${icon("x")}</button>`,
            ]),
          )
        : "";
      bind("[data-remove]", "click", (e, el) => {
        queue.splice(Number(el.dataset.remove), 1);
        render();
      });
      window.lucide?.createIcons();
    }
    function add(files, folder = false) {
      if (busy) return;
      let ignored = 0;
      for (const file of files) {
        if (
          folder &&
          !(
            /\.(cif|xml|vasp)$/i.test(file.name) ||
            /^(POSCAR|CONTCAR)$/i.test(file.name)
          )
        ) {
          ignored++;
          continue;
        }
        if (
          queue.some(
            (q) =>
              q.file.name === file.name &&
              q.file.size === file.size &&
              q.file.lastModified === file.lastModified,
          )
        )
          continue;
        if (queue.length >= 100) {
          toast("单批最多 100 个文件，剩余文件请分批导入");
          break;
        }
        queue.push({
          file,
          status: file.size > 25 * 1024 * 1024 ? "error" : "new",
          error: file.size > 25 * 1024 * 1024 ? "文件超过 25 MB" : "",
        });
      }
      render();
      if (ignored) toast(`已跳过 ${ignored} 个非结构文件`);
    }
    const formData = (q) => {
      const data = new FormData();
      data.append("file", q.file);
      data.append("fmt", $("#file-format").value);
      return data;
    };
    async function process(save) {
      if (busy) return;
      busy = true;
      const controls = [
        ...main.querySelectorAll("input,select,#choose-folder,#queue-clear"),
      ];
      controls.forEach((el) => (el.disabled = true));
      try {
        for (const q of queue) {
          if (state.generation !== generation) break;
          if (
            q.status === "imported" ||
            (save && q.status !== "ready") ||
            q.file.size > 25 * 1024 * 1024
          )
            continue;
          q.status = save ? "saving" : "checking";
          q.error = "";
          render();
          try {
            const data = formData(q);
            if (save) {
              data.append(
                "name",
                queue.length === 1
                  ? $("#import-name").value
                  : q.file.name.slice(0, 120),
              );
              data.append("project_id", $("#project").value);
              data.append("tags", $("#import-tags").value);
              const record = await api("/import", {
                method: "POST",
                body: data,
              });
              q.id = record.id;
              q.status = "imported";
              state.activeMaterial = record.id;
            } else {
              q.parsed = await api("/import-preview", {
                method: "POST",
                body: data,
              });
              q.status = "ready";
            }
          } catch (error) {
            q.status = "error";
            q.error = error.message;
          }
          if (state.generation === generation) render();
        }
      } finally {
        busy = false;
        controls.forEach((el) => (el.disabled = false));
        if (state.generation === generation) render();
      }
    }
    bind("#file", "change", (e) => add(e.target.files));
    bind("#folder-files", "change", (e) => add(e.target.files, true));
    bind("#choose-folder", "click", () => $("#folder-files").click());
    bind("#queue-clear", "click", () => {
      queue = [];
      $("#file").value = "";
      $("#folder-files").value = "";
      render();
    });
    bind("#file-format", "change", () => {
      queue.forEach((q) => {
        if (q.status !== "imported") {
          q.status = "new";
          q.parsed = null;
          q.error = "";
        }
      });
      render();
    });
    bind("#preview", "click", () => process(false));
    bind("#import-save", "click", () => process(true));
    const zone = $("#dropzone");
    zone.addEventListener("dragover", (e) => {
      e.preventDefault();
      if (!busy) zone.classList.add("drag");
    });
    zone.addEventListener("dragleave", () => zone.classList.remove("drag"));
    zone.addEventListener("drop", (e) => {
      e.preventDefault();
      zone.classList.remove("drag");
      add(e.dataTransfer.files);
    });
    render();
  };
}
