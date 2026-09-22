const { chromium } = require(process.env.MATPILOT_PLAYWRIGHT || "playwright");
const sharp = require(process.env.MATPILOT_SHARP || "sharp");
const fs = require("fs");
const path = require("path");
const assert = require("assert/strict");
const root = path.resolve(__dirname, "..");
const screenshots = path.join(root, "docs/images/v1.2");
const output = path.join(root, "work/browser-verification");
const base = process.env.MATPILOT_TEST_URL || "http://127.0.0.1:8767";

(async () => {
  fs.mkdirSync(screenshots, { recursive: true });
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
  page.on("pageerror", (e) => {
    errors.push(e.stack);
    console.error(e.stack);
  });
  page.on("console", (m) => {
    if (m.type() === "error") console.error(m.text());
  });
  const noOverflow = async (target) =>
    assert(
      await target.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      "horizontal overflow",
    );
  const save = async (name) =>
    page.screenshot({
      path: path.join(screenshots, name + ".png"),
      fullPage: true,
    });
  async function download(selector, name) {
    const promise = page.waitForEvent("download");
    await page.locator(selector).click();
    const file = await promise;
    await file.saveAs(path.join(output, name));
    assert.equal(await file.failure(), null);
  }
  try {
    await page.goto(base + "/#/overview");
    await page.locator("[data-demo-workflow]").first().waitFor();
    await noOverflow(page);
    await save("overview");
    await page.locator("[data-demo-workflow]").first().click();
    await page.locator("#xrd-chart").waitFor({ timeout: 60000 });
    await page
      .locator(".comparison-source")
      .filter({ hasText: "非实测" })
      .waitFor();
    assert.equal(
      await page
        .locator("#material option:checked")
        .textContent()
        .then((x) => x.trim()),
      "Si / 硅",
    );
    await noOverflow(page);
    await save("xrd-comparison");
    await download('[data-figure="svg"]', "xrd.svg");
    assert(
      fs
        .readFileSync(path.join(output, "xrd.svg"), "utf8")
        .includes("Synthetic comparison (not measured)"),
    );
    await download('[data-figure="png"]', "xrd.png");
    const plotStats = await sharp(path.join(output, "xrd.png")).stats();
    assert(plotStats.channels[0].stdev > 10);
    const chosen = await page.locator("#material").inputValue();
    await page.locator("#xrd-fwhm").fill("0.30");
    assert(await page.locator('[data-figure="png"]').isDisabled());
    assert(await page.locator("#xrd-to-spectrum").isDisabled());
    await page.locator("#xrd-run").click();
    await page.waitForFunction(
      () => !document.querySelector("#xrd-export").disabled,
    );
    await page.locator("#xrd-to-spectrum").click();
    await page
      .locator("#spectrum-result")
      .filter({ hasText: "来源分析记录" })
      .waitFor();
    await page.locator("#spectrum-run").click();
    await page.locator("#spectrum-chart").waitFor();
    await save("spectrum-handoff");
    await page.goto(base + "/#/structure/" + chosen);
    await page.locator("#crystal canvas").waitFor();
    const canvas = page.locator("#crystal canvas");
    const before = await canvas.screenshot();
    const stats = await sharp(before).stats();
    assert(stats.channels.some((c) => c.stdev > 7));
    await page.waitForTimeout(500);
    assert(!before.equals(await canvas.screenshot()));
    await page.locator("#view-rotate").click();
    await page.waitForTimeout(150);
    const stopped = await canvas.screenshot();
    const box = await canvas.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(
      box.x + box.width / 2 + 80,
      box.y + box.height / 2 + 40,
      { steps: 10 },
    );
    await page.mouse.up();
    assert(!stopped.equals(await canvas.screenshot()));
    await save("structure-workflow");
    await page.locator(".workflow-bar a").filter({ hasText: "POSCAR" }).click();
    await page.locator("#convert-preview").click();
    await page.waitForFunction(
      () => !document.querySelector("#download-structure").disabled,
    );
    assert.equal(await page.locator("#material").inputValue(), chosen);
    await download("#download-structure", "POSCAR");
    const cif = await page.request
      .get(`${base}/api/materials/${chosen}/export?fmt=cif`)
      .then((r) => r.body());
    await page.goto(base + "/#/import");
    await page.locator("#file").setInputFiles([
      { name: "silicon-a.cif", mimeType: "text/plain", buffer: cif },
      { name: "silicon-b.cif", mimeType: "text/plain", buffer: cif },
      {
        name: "invalid.cif",
        mimeType: "text/plain",
        buffer: Buffer.from("not a CIF"),
      },
    ]);
    await page.locator("#preview").click();
    await page
      .locator("#queue-status")
      .filter({ hasText: "待导入 2" })
      .waitFor({ timeout: 60000 });
    await save("batch-validation");
    await page.locator("#import-save").click();
    await page
      .locator("#queue-status")
      .filter({ hasText: "已导入 2" })
      .waitFor({ timeout: 60000 });
    assert(await page.locator("#import-save").isDisabled());
    await page.locator("#preview").click();
    await page
      .locator("#preview-result tr")
      .filter({ hasText: "未通过" })
      .waitFor();
    assert(await page.locator("#import-save").isDisabled());
    await page.goto(base + "/#/mechanical");
    await page.locator("#mechanical-demo").click();
    await page.locator("#mechanical-chart").waitFor({ timeout: 60000 });
    assert(
      (
        await page.locator(".measurement-metrics strong").first().textContent()
      ).includes("200"),
    );
    await save("tensile-analysis");
    await download('[data-figure="svg"]', "tensile.svg");
    await page.locator("#elastic-high").fill("0.3");
    assert(await page.locator("#mechanical-export").isDisabled());
    await page.locator("#mechanical-run").click();
    await page.waitForFunction(
      () => !document.querySelector("#mechanical-export").disabled,
    );
    await page.locator("#mechanical-status a").click();
    await page.locator("#mechanical-chart").waitFor();
    await download('[data-figure="png"]', "tensile-history.png");
    for (const size of [
      { width: 390, height: 844 },
      { width: 768, height: 1024 },
    ]) {
      const mobile = await browser.newPage({ viewport: size });
      mobile.on("pageerror", (e) => errors.push(e.message));
      for (const route of [
        "overview",
        "xrd/" + chosen,
        "import",
        "mechanical",
        "structure/" + chosen,
      ]) {
        await mobile.goto(base + "/#/" + route);
        await mobile.locator("h1").waitFor();
        await noOverflow(mobile);
        if (route === "mechanical") {
          await mobile.locator("#mechanical-demo").click();
          await mobile.locator("#mechanical-chart").waitFor();
          await noOverflow(mobile);
        }
        if (route.startsWith("structure")) {
          const canvas = mobile.locator("#crystal canvas");
          await canvas.waitFor();
          const picture = await canvas.screenshot();
          const stat = await sharp(picture).stats();
          assert(stat.channels.some((c) => c.stdev > 7));
          await mobile.waitForTimeout(500);
          assert(!picture.equals(await canvas.screenshot()));
        }
        await mobile.screenshot({
          path: path.join(
            screenshots,
            `${size.width}-${route.split("/")[0]}.png`,
          ),
          fullPage: true,
        });
      }
      await mobile.close();
    }
    assert.deepEqual(errors, []);
    const result = {
      passed: true,
      errors,
      desktop: [1440, 1000],
      mobile: [
        [390, 844],
        [768, 1024],
      ],
      checks: [
        "demo workflow",
        "XRD SVG and PNG",
        "changed parameters invalidate export",
        "spectrum handoff",
        "3D pixels animation and drag",
        "POSCAR material continuity",
        "batch partial failure and retry",
        "tensile analysis and history export",
        "responsive no overflow",
      ],
    };
    fs.writeFileSync(
      path.join(output, "results.json"),
      JSON.stringify(result, null, 2),
    );
    console.log(JSON.stringify(result));
  } catch (error) {
    await page.screenshot({
      path: path.join(output, "failure.png"),
      fullPage: true,
    });
    console.error(errors, error);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
