const { chromium } = require(process.env.MATPILOT_PLAYWRIGHT || "playwright");
const sharp = require(process.env.MATPILOT_SHARP || "sharp");
const assert = require("assert/strict");
const fs = require("fs");
const path = require("path");
const base = process.env.MATPILOT_TEST_URL || "http://127.0.0.1:8773";
const output = path.resolve(__dirname, "../docs/images/v1.3");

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
  const snap = async (name) =>
    page.screenshot({ path: path.join(output, name + ".png"), fullPage: true });
  const noOverflow = async () =>
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
  const canvasCheck = async () => {
    const canvas = page.locator("#model-canvas canvas");
    const first = await canvas.screenshot();
    const stats = await sharp(first).stats();
    assert(
      stats.channels.some((c) => c.max - c.min > 50 && c.stdev > 1),
      "blank 3D scene",
    );
    await page.waitForTimeout(300);
    assert(!first.equals(await canvas.screenshot()), "3D scene is not moving");
    return canvas;
  };
  try {
    await page.route("**/api/materials?*", (route) =>
      route.fulfill({ json: { items: [], total: 0 } }),
    );
    await page.goto(base + "/#/modeling");
    await page
      .locator("#model-summary")
      .filter({ hasText: "4 原子" })
      .waitFor();
    await canvasCheck();
    await snap("first-use-preview");
    await page.unroute("**/api/materials?*");
    const created = page.waitForResponse(
      (r) =>
        r.url().endsWith("/api/model/build") &&
        r.request().postDataJSON()?.save,
    );
    await page.locator("#model-copper").click();
    const model = await (await created).json();
    await page.waitForURL(base + "/#/modeling/" + model.material_id);
    await page.locator("#edit-operation").waitFor();
    let canvas = await canvasCheck();
    await page.locator("#model-rotate").click();
    const before = await canvas.screenshot();
    const box = await canvas.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(
      box.x + box.width / 2 + 90,
      box.y + box.height / 2 + 35,
      { steps: 10 },
    );
    await page.mouse.up();
    assert(
      !before.equals(await canvas.screenshot()),
      "3D drag did not change view",
    );
    await page.locator("#model-reset").click();
    await noOverflow();
    await snap("model-editor");
    await page.locator("#edit-operation").selectOption("vacancy");
    await page.locator("#model-preview").click();
    await page
      .locator("#model-summary")
      .filter({ hasText: "3 原子" })
      .waitFor();
    await page.locator("#edit-index").selectOption("2");
    assert(
      await page.locator("#model-save").isDisabled(),
      "stale preview can be saved",
    );
    await page.locator("#model-preview").click();
    await page.waitForFunction(
      () => !document.querySelector("#model-save").disabled,
    );
    await page.locator("#model-save").click();
    await page.getByRole("link", { name: "继续编辑", exact: true }).waitFor();
    assert(
      await page.locator("#model-save").isDisabled(),
      "duplicate save enabled",
    );
    await snap("vacancy-provenance");
    await page.getByRole("tab", { name: "晶胞与表面", exact: true }).click();
    await page.locator("#cell-operation").selectOption("slab");
    await page.locator("#model-preview").click();
    await page
      .locator("#model-summary")
      .filter({ hasText: "20 原子" })
      .waitFor();
    await canvasCheck();
    await snap("slab-preview");
    await page.getByRole("tab", { name: "本地弛豫", exact: true }).click();
    await page.locator("#relax-run").click();
    await page
      .locator("#model-result")
      .filter({ hasText: "达到力收敛阈值" })
      .waitFor({ timeout: 60000 });
    await snap("emt-relaxation");
    await page.getByRole("tab", { name: "计算输入", exact: true }).click();
    await page.locator("#input-engine").selectOption("qe");
    await page.locator("#input-run").click();
    await page.locator("#input-download").waitFor();
    const downloading = page.waitForEvent("download");
    await page.locator("#input-download").click();
    const downloaded = await downloading;
    assert.equal(await downloaded.failure(), null);
    await snap("qe-input-package");
    await page.getByRole("link", { name: "分析记录", exact: true }).click();
    await page
      .locator("tr")
      .filter({ hasText: "计算输入" })
      .first()
      .getByRole("link")
      .click();
    await page.locator("#input-download").waitFor();
    await noOverflow();
    await snap("input-history");
    await page.getByRole("link", { name: "建模工作台", exact: true }).click();
    await page.locator("#edit-operation").waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator("#model-reset").click();
    await canvasCheck();
    await noOverflow();
    await snap("mobile-modeling");
    assert.deepEqual(errors, []);
    console.log(
      JSON.stringify({
        desktop: true,
        mobile: true,
        canvas_pixels: true,
        rotation: true,
        drag: true,
        vacancy: true,
        stale_preview_guard: true,
        slab: true,
        emt: true,
        download: true,
        history: true,
        js_errors: errors,
      }),
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
