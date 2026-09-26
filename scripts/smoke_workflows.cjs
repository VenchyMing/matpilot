const { chromium } = require(process.env.MATPILOT_PLAYWRIGHT || "playwright");
const sharp = require(process.env.MATPILOT_SHARP || "sharp");
const assert = require("assert/strict");
const fs = require("fs");
const path = require("path");
const base = process.env.MATPILOT_TEST_URL || "http://127.0.0.1:8775";
const output = process.env.MATPILOT_SCREENSHOTS ? path.resolve(process.env.MATPILOT_SCREENSHOTS) : path.resolve(__dirname, "../docs/images/v1.4");

(async () => {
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
    const r = await page.request.post(base + "/api" + url, {
      headers: { "X-MatPilot": "1" },
      data,
    });
    assert(r.ok(), await r.text());
    return r.json();
  };
  const snap = (name) =>
    page.screenshot({ path: path.join(output, name + ".png"), fullPage: true });
  const overflow = async () => {
    await page.waitForTimeout(400);
    const outside = await page.evaluate(() =>
      [...document.querySelectorAll("main *")]
        .filter((e) => e.getBoundingClientRect().right > innerWidth + 1)
        .map((e) => ({
          tag: e.tagName,
          id: e.id,
          class: e.className,
          right: e.getBoundingClientRect().right,
        }))
        .slice(0, 12),
    );
    if (outside.length) await snap("overflow-debug");
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      JSON.stringify(outside),
    );
  };
  const canvas = async (selector) => {
    const stats = await sharp(
      await page.locator(selector).screenshot(),
    ).stats();
    assert(
      stats.channels.some((c) => c.stdev > 1 && c.max - c.min > 50),
      "blank chart",
    );
  };
  try {
    const demo = await post("/demo/workflow");
    await page.goto(
      `${base}/#/xrd/${demo.material_id}?analysis=${demo.analysis_id}`,
    );
    await page.locator("#fit-confirm").check();
    const fitResponse = page.waitForResponse((r) =>
      r.url().endsWith("/xrd-fit"),
    );
    await page.locator("#xrd-fit").click();
    const fit = await (await fitResponse).json();
    assert(fit.fit.converged, JSON.stringify(fit));
    await page.locator("#xrd-residual").waitFor();
    await canvas("#xrd-chart");
    await canvas("#xrd-residual");
    assert(
      await page.getByText("合成对比谱 · 非实测", { exact: false }).count(),
    );
    await overflow();
    await snap("xrd-profile-fit");
    let downloading = page.waitForEvent("download");
    await page.locator("#fit-csv").click();
    await (await downloading).saveAs(path.join(output, "fit.csv"));
    downloading = page.waitForEvent("download");
    await page.locator('[data-figure="svg"]').click();
    await (await downloading).saveAs(path.join(output, "fit.svg"));
    await page.locator("#xrd-fwhm").fill("0.3");
    assert(await page.locator("#xrd-fit").isDisabled());
    assert(await page.locator("#fit-csv").isDisabled());
    await page.goto(`${base}/#/analyses/${fit.analysis_id}`);
    await page.locator("#xrd-residual").waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    await overflow();
    await canvas("#xrd-residual");
    await snap("mobile-xrd-fit");
    await page.setViewportSize({ width: 1440, height: 1000 });
    const copper = await post("/model/build", {
      name: "Cu workflow",
      spacegroup: 225,
      sites: [{ element: "Cu", fractional: [0, 0, 0] }],
      save: true,
    });
    await page.goto(`${base}/#/modeling/${copper.material_id}`);
    await page.locator('[data-model-tab="engine"]').click();
    await page
      .locator("#job-potential")
      .setInputFiles(process.env.MATPILOT_TEST_POTENTIAL);
    await page
      .locator("#job-reference")
      .fill(
        "LAMMPS distribution: Cu_mishin1.eam.alloy; Phys Rev B 63 224106 (2001)",
      );
    const jobResponse = page.waitForResponse(
      (r) => r.url().endsWith("/api/jobs") && r.request().method() === "POST",
    );
    await page.locator("#job-run").click();
    const job = await (await jobResponse).json();
    assert(job.analysis_id, JSON.stringify(job));
    await page.locator("#job-save").waitFor({ timeout: 60000 });
    assert(await page.getByText("计算完成", { exact: true }).count());
    await canvas("#job-energy");
    await canvas("#model-canvas canvas");
    await overflow();
    await snap("lammps-completed");
    downloading = page.waitForEvent("download");
    await page.locator("#job-archive").click();
    await (await downloading).saveAs(path.join(output, "job.zip"));
    await page.setViewportSize({ width: 390, height: 844 });
    await overflow();
    await snap("mobile-lammps");
    await page.locator("#job-save").click();
    await page.waitForURL(/#\/structure\/MAT-/);
    await page.goto(`${base}/#/analyses/${job.analysis_id}`);
    await page.locator("#job-energy").waitFor();
    await overflow();
    await page
      .locator("#analysis-chart")
      .screenshot({ path: path.join(output, "job-history.png") });
    assert.deepEqual(errors, []);
    console.log(
      JSON.stringify({
        fit: fit.analysis_id,
        job: job.analysis_id,
        errors,
        viewports: ["1440x1000", "390x844"],
      }),
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
