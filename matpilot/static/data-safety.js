export function createDataSafety(ui) {
  const {
    $,
    api,
    main,
    header,
    section,
    button,
    field,
    escape,
    table,
    bind,
    toast,
    empty,
  } = ui;
  async function trashPage() {
    const items = await api("/trash");
    main.innerHTML =
      header("回收站", `${items.length} 条材料记录`) +
      section(
        "已移除的材料",
        items.length
          ? table(
              ["材料", "化学式", "移除时间", "操作"],
              items.map((item) => [
                escape(item.name),
                escape(item.formula),
                escape(item.deleted_at),
                `<button class="icon-button" title="恢复材料" data-restore="${escape(item.id)}">${ui.icon("undo-2")}</button>
         <button class="icon-button danger" title="永久删除" data-purge="${escape(item.id)}">${ui.icon("trash-2")}</button>`,
              ]),
            )
          : empty("回收站为空"),
      );
    main.querySelectorAll("[data-restore]").forEach((el) =>
      el.addEventListener("click", async () => {
        el.disabled = true;
        try {
          await api(`/trash/${el.dataset.restore}/restore`, { method: "POST" });
          await trashPage();
          toast("材料已恢复");
        } catch (error) {
          toast(error.message);
          el.disabled = false;
        }
      }),
    );
    main.querySelectorAll("[data-purge]").forEach((el) =>
      el.addEventListener("click", () => {
        const id = el.dataset.purge;
        const dialog = $("#dialog");
        dialog.innerHTML = `<h2>永久删除材料记录</h2><p>此操作不可撤销。原始文件和分析快照仍保留。</p>${field("输入材料编号 " + id, '<input id="purge-confirm" autocomplete="off">')}<div class="actions">${button("purge-cancel", "取消", "x")}${button("purge-submit", "永久删除", "trash-2")}</div>`;
        dialog.showModal();
        bind("#purge-cancel", "click", () => dialog.close());
        bind("#purge-submit", "click", async () => {
          await api(`/trash/${id}/purge`, {
            method: "POST",
            body: { confirmation: $("#purge-confirm").value },
          });
          dialog.close();
          await trashPage();
        });
      }),
    );
    window.lucide?.createIcons();
  }
  function recoveryMarkup() {
    return section(
      "校验与恢复",
      `<div class="form-grid">${field("备份 ZIP", '<input id="restore-file" type="file" accept=".zip">')}</div><div class="actions">${button("backup-inspect", "校验备份", "shield-check")}${button("backup-restore", "恢复到新目录", "folder-plus")}</div><pre id="restore-result" class="code-output" aria-live="polite"></pre>`,
    );
  }
  function bindRecovery() {
    let verified = null;
    $("#backup-restore").disabled = true;
    bind("#restore-file", "change", () => {
      verified = null;
      $("#backup-restore").disabled = true;
      $("#restore-result").textContent = "";
    });
    bind("#backup-inspect", "click", async () => {
      const file = $("#restore-file").files[0];
      if (!file) throw Error("请选择备份文件");
      const form = new FormData();
      form.append("file", file);
      const report = await api("/backup/inspect", {
        method: "POST",
        body: form,
      });
      verified = file;
      $("#restore-result").textContent =
        `校验通过\n材料 ${report.counts.materials} · 项目 ${report.counts.projects} · 分析 ${report.counts.analyses}\n创建时间 ${report.created_at}\n数据库版本 ${report.schema}`;
      $("#backup-restore").disabled = false;
    });
    bind("#backup-restore", "click", async () => {
      if (!verified || verified !== $("#restore-file").files[0])
        throw Error("请先校验当前备份");
      const form = new FormData();
      form.append("file", verified);
      form.append("confirmed", "true");
      const report = await api("/backup/restore", {
        method: "POST",
        body: form,
      });
      $("#restore-result").textContent =
        `恢复完成，当前数据库未改变。\n新数据目录：${report.directory}`;
      toast("已恢复到独立目录");
    });
  }
  return { trashPage, recoveryMarkup, bindRecovery };
}
