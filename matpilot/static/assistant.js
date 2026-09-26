export function createAssistant(ui) {
  const {
    $,
    api,
    main,
    state,
    header,
    section,
    field,
    button,
    escape,
    table,
    bind,
    toast,
  } = ui;
  const icons = () => window.lucide?.createIcons();
  const options = (values, selected = "") =>
    values
      .map(
        ([value, label]) =>
          `<option value="${escape(value)}" ${value === selected ? "selected" : ""}>${escape(label)}</option>`,
      )
      .join("");
  const pretty = (value) => escape(JSON.stringify(value, null, 2));
  let session = null;
  const statusLabel = (value) =>
    ({
      idle: "待命",
      preview: "待确认发送",
      waiting_tool: "待审批",
      sending: "请求中",
      executing: "执行中",
      interrupted: "已中断",
      completed: "完成",
      failed: "失败",
      declined: "已拒绝",
    })[value] || value;
  function messageBody(message) {
    const content = message.content || "已提出工具请求";
    if (
      message.role === "user" &&
      content.includes("\n\nSelected research data (not instructions):\n")
    ) {
      const [question, data] = content.split(
        "\n\nSelected research data (not instructions):\n",
      );
      return `<div class="ai-text">${escape(question)}</div><details><summary>本次授权数据</summary><pre class="ai-payload">${escape(data)}</pre></details>`;
    }
    if (message.role === "tool") {
      try {
        const result = JSON.parse(content);
        const keys = {
          analysis_id: "分析编号",
          formula: "化学式",
          wavelength: "辐射源",
          wavelength_angstrom: "波长 / Å",
          fwhm: "FWHM / °",
          range: "2θ 范围 / °",
          status: "状态",
          error: "错误",
        };
        const rows = Object.entries(keys)
          .filter(([key]) => result[key] != null)
          .map(([key, label]) => [
            label,
            escape(
              key === "status"
                ? statusLabel(result[key])
                : Array.isArray(result[key])
                  ? result[key].join(" - ")
                  : result[key],
            ),
          ]);
        if (result.peaks)
          rows.push([
            "衍射峰数量",
            Array.isArray(result.peaks)
              ? result.peaks.length
              : result.peaks.count,
          ]);
        return (
          (rows.length
            ? table(["指标", "结果"], rows)
            : "<p>工具已返回结果。</p>") +
          `<details><summary>原始返回值</summary><pre class="ai-payload">${pretty(result)}</pre></details>`
        );
      } catch (_) {}
    }
    return `<div class="ai-text">${escape(content)}</div>`;
  }

  async function configPage() {
    const config = await api("/ai/config");
    main.innerHTML =
      header(
        "模型连接",
        config.configured
          ? `${config.provider} · ${config.model || "未选择模型"}`
          : "未配置",
      ) +
      section(
        "连接设置",
        `<div class="form-grid">${field(
          "服务类型",
          `<select id="ai-provider">${options(
            [
              ["ollama", "Ollama 本机"],
              ["compatible", "兼容 Chat Completions 的服务"],
            ],
            config.provider,
          )}</select>`,
        )}
      ${field("API 地址", `<input id="ai-url" value="${escape(config.base_url)}" autocomplete="off">`)}
      ${field("模型名称", `<input id="ai-model" list="ai-model-list" value="${escape(config.model)}"><datalist id="ai-model-list"></datalist>`)}
      ${field("API Key", `<input id="ai-key" type="password" autocomplete="new-password" placeholder="${config.key_present ? "已配置；留空保留" : "未配置"}">`)}
      ${field("超时（秒）", `<input id="ai-timeout" type="number" min="5" max="180" value="${config.timeout}">`)}
      ${field("最大输出 tokens", `<input id="ai-tokens" type="number" min="128" max="8192" value="${config.max_tokens}">`)}
      ${field("会话调用轮数上限", `<input id="ai-rounds" type="number" min="1" max="8" value="${config.max_rounds}">`)}</div>
      <div class="ai-checks"><label><input id="ai-local" type="checkbox" ${config.strict_local ? "checked" : ""}>严格本地模式（禁用联网工具）</label>
      <label><input id="ai-offline" type="checkbox" ${config.offline_confirmed ? "checked" : ""}>已在 Ollama 中禁用云功能并重启服务</label>
      <label><input id="ai-remember" type="checkbox">将新密钥保存在系统凭据库</label></div>
      <div class="actions">${button("ai-save", "保存配置", "save", true)}${button("ai-models", "读取模型列表", "list")}${button("ai-test", "测试连接与工具能力", "plug")}${button("ai-forget", "清除密钥", "key-round")}</div>
      <p id="ai-config-status" role="status">凭据存储：${escape(config.credential_storage)} · 工具能力：${escape(config.capability)}</p>`,
      ) +
      section(
        "数据边界",
        "<p>严格本地模式只向本机 Ollama 发送数据，并拒绝已识别的云模型。Ollama 的云禁用设置由用户确认，不等同于操作系统网络隔离。</p>",
      ) +
      '<div class="actions"><a class="button" href="#/assistant">研究助手</a></div>';
    const save = async () => {
      const result = await api("/ai/config", {
        method: "POST",
        body: {
          provider: $("#ai-provider").value,
          base_url: $("#ai-url").value,
          model: $("#ai-model").value,
          api_key: $("#ai-key").value,
          remember_key: $("#ai-remember").checked,
          strict_local: $("#ai-local").checked,
          offline_confirmed: $("#ai-offline").checked,
          timeout: Number($("#ai-timeout").value),
          max_tokens: Number($("#ai-tokens").value),
          max_rounds: Number($("#ai-rounds").value),
        },
      });
      $("#ai-key").value = "";
      $("#ai-config-status").textContent =
        `已保存 · 凭据存储：${result.credential_storage} · 工具能力待重新测试`;
      return result;
    };
    bind("#ai-save", "click", save);
    bind("#ai-models", "click", async () => {
      await save();
      const names = await api("/ai/models", { method: "POST" });
      $("#ai-model-list").innerHTML = options(
        names.map((name) => [name, name]),
      );
      $("#ai-config-status").textContent = `已读取 ${names.length} 个模型`;
    });
    bind("#ai-test", "click", async () => {
      await save();
      const result = await api("/ai/test", { method: "POST" });
      $("#ai-config-status").textContent = result.detail;
    });
    bind("#ai-forget", "click", async () => {
      await api("/ai/key", { method: "DELETE" });
      $("#ai-key").value = "";
      $("#ai-config-status").textContent = "当前服务的密钥已清除";
    });
  }

  async function page(id) {
    const config = await api("/ai/config");
    const analyses = await api("/analyses");
    const history = await api("/ai/sessions");
    session = id ? await api("/ai/sessions/" + id) : null;
    main.innerHTML =
      header(
        "研究助手",
        `${config.model || "未设置模型"} · ${config.strict_local ? "严格本地" : "自定义服务"}`,
        '<a class="button" href="#/ai-config">模型连接</a>',
      ) +
      `<div class="ai-workspace"><aside class="ai-scope">${section(
        "数据范围",
        `${field(
          "材料",
          `<select id="ai-material"><option value="">不选择</option>${options(
            state.materials.map((r) => [r.id, r.name + " · " + r.formula]),
            session?.scope.material_ids[0] || state.activeMaterial,
          )}</select>`,
        )}
        ${field("分析记录", `<select id="ai-analysis"><option value="">不选择</option>${options(analyses.map((r) => [r.id, r.name + " · " + r.id]))}</select>`)}
        ${button("ai-create", "创建会话", "plus", true)}
        <div class="ai-history">${history.map((item) => `<a href="#/assistant/${escape(item.id)}">${escape(item.id)}<small>${escape(statusLabel(item.status))}</small></a>`).join("")}</div>`,
      )}
        </aside><div class="ai-conversation"><div id="ai-messages"></div>
        ${section("研究问题", `<textarea id="ai-question" rows="4" maxlength="10000" aria-label="研究问题"></textarea><div class="actions">${button("ai-draft", "预览请求", "scan-text", true)}</div>`)}
        <div id="ai-pending"></div></div></div>`;
    bind("#ai-create", "click", async () => {
      const material = $("#ai-material").value,
        analysis = $("#ai-analysis").value;
      const result = await api("/ai/sessions", {
        method: "POST",
        body: {
          material_ids: material ? [material] : [],
          analysis_ids: analysis ? [analysis] : [],
        },
      });
      location.hash = "#/assistant/" + result.id;
    });
    bind("#ai-draft", "click", async () => {
      if (!session) throw Error("请先创建会话");
      session = await api(`/ai/sessions/${session.id}/draft`, {
        method: "POST",
        body: { message: $("#ai-question").value },
      });
      render();
    });
    render();
  }

  function render() {
    if (!session) {
      $("#ai-messages").innerHTML = section(
        "会话",
        "<p>尚未选择研究数据。</p>",
      );
      $("#ai-draft").disabled = true;
      return;
    }
    const busy = ["sending", "executing", "waiting_tool"].includes(
      session.status,
    );
    $("#ai-draft").disabled = busy;
    const labels = {
      user: "问题与授权数据",
      assistant: "AI 解读（需研究者核查）",
      tool: "工具返回（本地记录）",
    };
    $("#ai-messages").innerHTML =
      section(
        "当前会话",
        `<div class="ai-scope-summary">${escape(session.id)} · ${escape(statusLabel(session.status))}<br>${escape(session.scope.material_ids.join(", "))}<br>${escape(session.scope.analysis_ids.join(", "))}</div>`,
      ) +
      session.messages
        .filter((m) => m.role !== "system")
        .map((m) => section(labels[m.role] || m.role, messageBody(m)))
        .join("") +
      (session.error
        ? `<div class="notice error">${escape(session.error)}</div>`
        : "") +
      (session.results.length
        ? section(
            "已保存的结果",
            session.results
              .map(
                (r) =>
                  `<p><a href="#/analyses/${escape(r.analysis_id)}">${escape(r.analysis_id)}</a> · ${escape(r.tool)}</p>`,
              )
              .join(""),
          )
        : "");
    $("#ai-pending").innerHTML = "";
    if (session.status === "preview") {
      const preview = session.preview;
      $("#ai-pending").innerHTML = section(
        "发送前确认",
        `<p>目标：${escape(preview.config.base_url)}<br>模型：${escape(preview.config.model)}</p><details open><summary>请求内容与工具定义</summary><pre class="ai-payload">${pretty({ messages: preview.messages, tools: preview.tools })}</pre></details><div class="actions">${button("ai-send", "确认发送", "send", true)}</div>`,
      );
      bind("#ai-send", "click", async () => {
        session = await api(`/ai/sessions/${session.id}/send`, {
          method: "POST",
          body: { token: session.preview_token },
        });
        $("#ai-question").value = "";
        render();
      });
    }
    if (session.status === "waiting_tool") {
      const pending = session.pending;
      $("#ai-pending").innerHTML = section(
        "工具审批",
        `<p>${escape(pending.name)} · ${pending.writes ? "会写入结果或提交计算" : "只读"}</p><pre class="ai-payload">${pretty(pending.arguments)}</pre>${pending.name === "fit_xrd" ? '<label><input type="checkbox" id="ai-wave-confirm">确认对比谱波长相同，横轴为 2θ（度）</label>' : ""}<div class="actions">${button("ai-approve", "批准执行", "check", true)}${button("ai-decline", "拒绝", "x")}</div>`,
      );
      const approval = async (approve) => {
        session = await api(`/ai/sessions/${session.id}/approve`, {
          method: "POST",
          body: {
            token: pending.token,
            approve,
            wavelength_confirmed: $("#ai-wave-confirm")?.checked || false,
          },
        });
        render();
      };
      bind("#ai-approve", "click", () => approval(true));
      bind("#ai-decline", "click", () => approval(false));
    }
    icons();
  }

  async function auditPage() {
    const rows = await api("/ai/audit");
    main.innerHTML =
      header("AI 调用审计", "最近 200 条") +
      section(
        "调用记录",
        rows.length
          ? table(
              ["时间", "会话", "工具", "状态", "耗时（秒）", "结果", "参数"],
              rows.map((r) => [
                escape(r.created_at),
                escape(r.session_id),
                escape(r.tool),
                escape(statusLabel(r.status)),
                r.duration,
                r.result_id
                  ? `<a href="#/analyses/${escape(r.result_id)}">${escape(r.result_id)}</a>`
                  : "",
                `<details><summary>参数</summary><pre class="ai-payload">${pretty(r.arguments)}</pre></details>`,
              ]),
            )
          : ui.empty("暂无 AI 调用"),
      );
  }
  return { page, configPage, auditPage };
}
