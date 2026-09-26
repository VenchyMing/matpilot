// Contract/UI smoke: an explicitly synthetic provider, never a real model claim.
const { chromium } = require(process.env.MATPILOT_PLAYWRIGHT || "playwright");
const http = require("http");
const fs = require("fs");
const path = require("path");
const assert = require("assert/strict");
const base = process.env.MATPILOT_TEST_URL || "http://127.0.0.1:8778";
const output = path.resolve(__dirname, "../docs/images/v1.5");

(async () => {
  const received = [];
  const fixture = http.createServer((req, res) => {
    let text = "";
    req.on("data", (chunk) => (text += chunk));
    req.on("end", () => {
      res.setHeader("Content-Type", "application/json");
      if (req.url === "/v1/models")
        return res.end(
          JSON.stringify({ data: [{ id: "fixture-not-a-real-model" }] }),
        );
      const body = JSON.parse(text);
      received.push(body);
      let message;
      if (body.tools?.[0]?.function?.name === "connection_probe")
        message = {
          role: "assistant",
          content: "",
          tool_calls: [
            {
              id: "probe1",
              type: "function",
              function: { name: "connection_probe", arguments: '{"ok":true}' },
            },
          ],
        };
      else if (body.messages.at(-1).role === "tool")
        message = {
          role: "assistant",
          content:
            "Fixture response: the selected tool returned a saved XRD analysis. This is an interface test, not real model reasoning.",
        };
      else {
        const id = JSON.stringify(body.messages).match(/MAT-[A-F0-9]+/)[0];
        message = {
          role: "assistant",
          content: "Fixture proposes an ideal powder XRD calculation.",
          tool_calls: [
            {
              id: "fixture-call-1",
              type: "function",
              function: {
                name: "calculate_xrd",
                arguments: JSON.stringify({
                  material_id: id,
                  wavelength: "CuKa",
                  low: 10,
                  high: 90,
                  fwhm: 0.15,
                }),
              },
            },
          ],
        };
      }
      res.end(JSON.stringify({ choices: [{ message }] }));
    });
  });
  await new Promise((resolve) => fixture.listen(0, "127.0.0.1", resolve));
  const endpoint = `http://127.0.0.1:${fixture.address().port}/v1`;
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({
    channel: "msedge",
    headless: true,
    args: ["--enable-unsafe-swiftshader"],
  });
  const page = await browser.newPage({
    viewport: { width: 1440, height: 1000 },
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const post = async (url, data = {}) => {
    const res = await page.request.post(base + "/api" + url, {
      headers: { "X-MatPilot": "1" },
      data,
    });
    assert(res.ok(), await res.text());
    return res.json();
  };
  const overflow = async () => {
    await page.waitForTimeout(400);
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      "horizontal overflow",
    );
  };
  const snap = async (name) => {
    await page.evaluate(() => window.scrollTo(0, 0));
    await overflow();
    await page.screenshot({
      path: path.join(output, name + ".png"),
      fullPage: true,
    });
  };
  try {
    await post("/demo");
    const material = (
      await (await page.request.get(base + "/api/materials?element=Si")).json()
    ).items[0];
    await page.goto(base + "/#/ai-config");
    await page.locator("#ai-provider").selectOption("compatible");
    await page.locator("#ai-url").fill(endpoint);
    await page.locator("#ai-model").fill("fixture-not-a-real-model");
    await page.locator("#ai-local").uncheck();
    await page.locator("#ai-key").fill("fixture-not-a-secret");
    await page.locator("#ai-test").click();
    await page.getByText("工具调用探测通过", { exact: false }).waitFor();
    await snap("model-connection-fixture");
    assert.equal(await page.locator("#ai-key").inputValue(), "");
    const before = (
      await (await page.request.get(base + "/api/analyses")).json()
    ).length;
    await page.goto(base + "/#/assistant");
    await page.locator("#ai-material").selectOption(material.id);
    await page.locator("#ai-create").click();
    await page.waitForURL(/#\/assistant\/CHAT-/);
    await page.locator("#ai-question").fill("计算这个材料的 CuKa XRD。");
    await page.locator("#ai-draft").click();
    await page.locator("#ai-send").waitFor();
    assert.equal(received.length, 1, "draft must not send research data");
    await snap("request-preview");
    await page.locator("#ai-send").click();
    await page.locator("#ai-approve").waitFor();
    assert.equal(
      (await (await page.request.get(base + "/api/analyses")).json()).length,
      before,
      "approval gate",
    );
    await snap("tool-approval");
    await page.locator("#ai-approve").click();
    await page.locator('#ai-messages a[href^="#/analyses/"]').waitFor();
    const link = await page
      .locator('#ai-messages a[href^="#/analyses/"]')
      .first()
      .getAttribute("href");
    const analysis = await (
      await page.request.get(base + "/api/analyses/" + link.split("/").at(-1))
    ).json();
    assert.equal(analysis.kind, "XRD");
    assert(analysis.result.peaks.length > 0);
    await page.locator("#ai-draft").click();
    await page.locator("#ai-send").click();
    await page.getByText("Fixture response:", { exact: false }).waitFor();
    await snap("assistant-result");
    const assistantUrl = page.url();
    await page.setViewportSize({ width: 390, height: 844 });
    await snap("assistant-mobile");
    await page.goto(base + "/#/ai-config");
    await page.locator("#ai-save").waitFor();
    await snap("connection-mobile");
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(base + "/#/ai-audit");
    await page.getByText("AI 调用审计", { exact: true }).last().waitFor();
    await snap("audit");
    await page.request.delete(base + "/api/materials/" + material.id, {
      headers: { "X-MatPilot": "1" },
    });
    await page.goto(base + "/#/trash");
    await page.locator(`[data-restore="${material.id}"]`).waitFor();
    await snap("trash");
    await page.locator(`[data-restore="${material.id}"]`).click();
    await page.getByText("回收站为空", { exact: true }).waitFor();
    const archive = await page.request.get(base + "/api/backup");
    const backupPath = path.join(output, "fixture-backup.zip");
    fs.writeFileSync(backupPath, await archive.body());
    await page.goto(base + "/#/settings");
    await page.locator("#restore-file").setInputFiles(backupPath);
    await page.locator("#backup-inspect").click();
    await page.getByText("校验通过", { exact: false }).waitFor();
    await snap("backup-validation");
    await page.locator("#backup-restore").click();
    await page
      .getByText("恢复完成，当前数据库未改变。", { exact: false })
      .waitFor();
    await snap("backup-recovery");
    assert.deepEqual(errors, []);
    fs.writeFileSync(
      path.join(output, "verification.json"),
      JSON.stringify(
        {
          provider: "synthetic HTTP fixture, NOT a real model",
          requests: received.length,
          desktop: "1440x1000",
          mobile: "390x844",
          analysis_id: analysis.id,
          browser_errors: errors,
          assistantUrl,
        },
        null,
        2,
      ),
    );
    console.log(
      JSON.stringify({
        ok: true,
        provider: "fixture",
        analysis_id: analysis.id,
        screenshots: output,
      }),
    );
  } finally {
    await page.request.delete(base + "/api/ai/key", {
      headers: { "X-MatPilot": "1" },
    });
    await post("/ai/config", {});
    await browser.close();
    await new Promise((resolve) => fixture.close(resolve));
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
