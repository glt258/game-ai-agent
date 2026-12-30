import {mkdirSync} from "node:fs";
import {resolve} from "node:path";

import {expect, test} from "@playwright/test";

const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";

test.describe.configure({mode: "serial"});

function screenshotPath(filename: string): string {
  const directory = resolve(process.env.WEB_UX_EVIDENCE_DIR ?? "test-results/ux-simplification");
  mkdirSync(directory, {recursive: true});
  return resolve(directory, filename);
}

async function readContrastRatios(page: import("@playwright/test").Page) {
  return page.evaluate(() => {
    const probe = document.createElement("span");
    probe.style.position = "fixed";
    probe.style.visibility = "hidden";
    document.body.append(probe);

    function color(property: "color" | "backgroundColor", token: string): [number, number, number] {
      probe.style.color = "transparent";
      probe.style.backgroundColor = "transparent";
      probe.style[property] = `var(${token})`;
      const computed = getComputedStyle(probe)[property];
      const values = computed.match(/[\d.]+/g);
      if (!values || values.length < 3) throw new Error(`Cannot resolve ${token}: ${computed}`);
      return [Number(values[0]), Number(values[1]), Number(values[2])];
    }

    function luminance(rgb: [number, number, number]): number {
      const channels = rgb.map((value) => {
        const channel = value / 255;
        return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
      });
      return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
    }

    function ratio(foreground: [number, number, number], background: [number, number, number]): number {
      const first = luminance(foreground);
      const second = luminance(background);
      return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05);
    }

    const panel = color("backgroundColor", "--panel");
    const canvas = color("backgroundColor", "--canvas");
    const warningBackground = color("backgroundColor", "--warning-bg");
    const dangerBackground = color("backgroundColor", "--danger-bg");
    const successBackground = color("backgroundColor", "--success-bg");
    const infoBackground = color("backgroundColor", "--info-bg");
    const text = color("color", "--text");
    const muted = color("color", "--muted");
    const accent = color("color", "--accent");
    const warning = color("color", "--warning");
    const danger = color("color", "--danger");
    const success = color("color", "--success");
    const info = color("color", "--info");
    const border = color("color", "--border-strong");
    const focus = color("color", "--focus");
    const accentBorder = color("color", "--accent-border");
    const successBorder = color("color", "--success-border");
    const warningBorder = color("color", "--warning-border");
    const dangerBorder = color("color", "--danger-border");
    const infoBorder = color("color", "--info-border");
    probe.remove();

    return {
      textOnPanel: ratio(text, panel),
      mutedOnCanvas: ratio(muted, canvas),
      accentOnPanel: ratio(accent, panel),
      warningOnWarningBackground: ratio(warning, warningBackground),
      dangerOnDangerBackground: ratio(danger, dangerBackground),
      successOnSuccessBackground: ratio(success, successBackground),
      infoOnInfoBackground: ratio(info, infoBackground),
      borderOnPanel: ratio(border, panel),
      focusOnPanel: ratio(focus, panel),
      accentBorderOnPanel: ratio(accentBorder, panel),
      successBorderOnPanel: ratio(successBorder, panel),
      warningBorderOnPanel: ratio(warningBorder, panel),
      dangerBorderOnPanel: ratio(dangerBorder, panel),
      infoBorderOnPanel: ratio(infoBorder, panel),
    };
  });
}

test("light and dark themes load before page content, persist, and meet contrast targets", async ({page}) => {
  const writeRequests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && request.method() !== "GET" && request.method() !== "OPTIONS") {
      writeRequests.push(`${request.method()} ${url.pathname}`);
    }
  });
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto(`/studio?character_id=${characterId}`);
  await expect(page.locator(".app-main")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect.poll(() => page.locator("body").evaluate((body) => getComputedStyle(body).backgroundColor))
    .toBe("rgb(246, 247, 249)");
  await page.screenshot({path: screenshotPath("theme-light-1440-studio.png")});

  const lightRatios = await readContrastRatios(page);
  for (const name of ["textOnPanel", "mutedOnCanvas", "accentOnPanel", "warningOnWarningBackground", "dangerOnDangerBackground", "successOnSuccessBackground", "infoOnInfoBackground"] as const) {
    expect(lightRatios[name], `${name} in light theme`).toBeGreaterThanOrEqual(4.5);
  }
  for (const name of ["borderOnPanel", "focusOnPanel", "accentBorderOnPanel", "successBorderOnPanel", "warningBorderOnPanel", "dangerBorderOnPanel", "infoBorderOnPanel"] as const) {
    expect(lightRatios[name], `${name} in light theme`).toBeGreaterThanOrEqual(3);
  }

  await page.getByRole("button", {name: "切换到深色模式"}).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect.poll(() => page.locator("body").evaluate((body) => getComputedStyle(body).backgroundColor))
    .toBe("rgb(11, 13, 16)");
  await expect.poll(() => page.evaluate(() => localStorage.getItem("game-ai-agent-theme"))).toBe("dark");

  await page.addInitScript(() => {
    document.addEventListener("DOMContentLoaded", () => {
      const state = window as Window & {__themeAtDomContentLoaded?: {theme: string; scheme: string; background: string}};
      state.__themeAtDomContentLoaded = {
        theme: document.documentElement.dataset.theme ?? "",
        scheme: getComputedStyle(document.documentElement).colorScheme,
        background: getComputedStyle(document.body).backgroundColor,
      };
    }, {once: true});
  });
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const earlyDarkState = await page.evaluate(() => {
    const state = window as Window & {__themeAtDomContentLoaded?: {theme: string; scheme: string; background: string}};
    return state.__themeAtDomContentLoaded;
  });
  expect(earlyDarkState).toEqual({theme: "dark", scheme: "dark", background: "rgb(11, 13, 16)"});
  await page.screenshot({path: screenshotPath("theme-dark-1440-studio.png")});

  const darkRatios = await readContrastRatios(page);
  for (const name of ["textOnPanel", "mutedOnCanvas", "accentOnPanel", "warningOnWarningBackground", "dangerOnDangerBackground", "successOnSuccessBackground", "infoOnInfoBackground"] as const) {
    expect(darkRatios[name], `${name} in dark theme`).toBeGreaterThanOrEqual(4.5);
  }
  for (const name of ["borderOnPanel", "focusOnPanel", "accentBorderOnPanel", "successBorderOnPanel", "warningBorderOnPanel", "dangerBorderOnPanel", "infoBorderOnPanel"] as const) {
    expect(darkRatios[name], `${name} in dark theme`).toBeGreaterThanOrEqual(3);
  }

  await page.setViewportSize({width: 1024, height: 768});
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole("button", {name: "切换到亮色模式"}).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({path: screenshotPath("theme-light-1024-studio.png")});
  expect(writeRequests).toEqual([]);
});

test("themes apply across creative pages and the PDF dialog at 1024px", async ({page}) => {
  const writeRequests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && request.method() !== "GET" && request.method() !== "OPTIONS") {
      writeRequests.push(`${request.method()} ${url.pathname}`);
    }
  });
  await page.setViewportSize({width: 1024, height: 768});
  await page.addInitScript(() => {
    localStorage.setItem("game-ai-agent-theme", "dark");
    document.addEventListener("DOMContentLoaded", () => {
      const state = window as Window & {__themeAtDomContentLoaded?: string};
      state.__themeAtDomContentLoaded = document.documentElement.dataset.theme ?? "";
    }, {once: true});
  });
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}`);
  await expect(page.locator("[data-draft-id]").first()).toBeVisible({timeout: 30_000});
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(await page.evaluate(() => (window as Window & {__themeAtDomContentLoaded?: string}).__themeAtDomContentLoaded)).toBe("dark");

  const issuePanel = page.getByLabel("当前草稿问题");
  await expect(issuePanel).toBeVisible();
  await expect.poll(() => issuePanel.evaluate((element) => getComputedStyle(element).backgroundColor))
    .toBe("rgb(17, 21, 26)");

  const characterSelect = page.getByLabel("选择世界观角色");
  await expect(characterSelect).toBeVisible();
  expect(await characterSelect.evaluate((element) => getComputedStyle(element).borderColor)).toBe("rgb(101, 115, 131)");
  const darkSelectedOption = await page.locator(".combat-designer-shell select option:checked").first().evaluate((element) => {
    const style = getComputedStyle(element);
    return {foreground: style.color, background: style.backgroundColor};
  });
  expect(darkSelectedOption).toEqual({foreground: "rgb(12, 24, 19)", background: "rgb(141, 211, 180)"});

  const disabled = page.locator("button:disabled, input:disabled, select:disabled").first();
  await expect(disabled).toBeVisible();
  expect(await disabled.evaluate((element) => getComputedStyle(element).cursor)).toBe("not-allowed");

  await page.keyboard.press("Tab");
  const focusStyle = await page.evaluate(() => {
    const element = document.activeElement;
    if (!(element instanceof HTMLElement)) return null;
    const style = getComputedStyle(element);
    return {outlineStyle: style.outlineStyle, outlineColor: style.outlineColor, outlineWidth: style.outlineWidth};
  });
  expect(focusStyle?.outlineStyle).toBe("solid");
  expect(focusStyle?.outlineColor).toBe("rgb(169, 191, 223)");
  expect(focusStyle?.outlineWidth).toBe("2px");

  let selectFocused = false;
  for (let index = 0; index < 40; index += 1) {
    if (await characterSelect.evaluate((element) => element === document.activeElement)) {
      selectFocused = true;
      break;
    }
    await page.keyboard.press("Tab");
  }
  expect(selectFocused).toBe(true);
  const focusedSelect = await characterSelect.evaluate((element) => {
    const style = getComputedStyle(element);
    return {outlineStyle: style.outlineStyle, outlineColor: style.outlineColor, outlineWidth: style.outlineWidth};
  });
  expect(focusedSelect).toEqual({outlineStyle: "solid", outlineColor: "rgb(169, 191, 223)", outlineWidth: "2px"});

  await page.screenshot({path: screenshotPath("theme-dark-1024-skills.png")});
  const nav = page.locator(".sidebar-nav");
  const destinations = [
    ["我的作品", "/saved-characters"],
    ["世界观资料", "/canon"],
    ["参考角色库", "/characters"],
    ["模型设置", "/studio/settings"],
    ["角色设计", "/studio"],
    ["技能设计", "/skills"],
  ] as const;
  for (const [label, path] of destinations) {
    await nav.getByRole("link", {name: label, exact: true}).click();
    await expect(page).toHaveURL(new RegExp(`${path.replaceAll("/", "\\/")}(?:\\?.*)?$`));
    await expect(page.locator(".app-main")).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }

  const actions = page.locator(".combat-designer-header-actions");
  const moreActions = actions.locator("details.header-secondary-actions");
  await moreActions.locator(":scope > summary").click();
  await moreActions.getByRole("button", {name: "导出 PDF", exact: true}).click();
  const dialog = page.getByRole("dialog", {name: "导出 PDF"});
  await expect(dialog).toBeVisible();
  await expect.poll(() => dialog.evaluate((element) => getComputedStyle(element).backgroundColor))
    .toBe("rgb(17, 21, 26)");
  const overlayColor = await page.locator(".pdf-export-backdrop").evaluate((element) => getComputedStyle(element).backgroundColor);
  expect(overlayColor).toContain("rgba(0, 0, 0");
  await page.screenshot({path: screenshotPath("theme-dark-1024-skills-modal.png")});
  await dialog.getByRole("button", {name: "关闭", exact: true}).click();

  await page.route(/\/pdf-export\/characters\/[^/]+\/sources(?:\?.*)?$/, (route) => route.fulfill({
    status: 503,
    contentType: "application/json",
    body: JSON.stringify({detail: "Synthetic export source failure"}),
  }));
  await moreActions.getByRole("button", {name: "导出 PDF", exact: true}).click();
  const failedDialog = page.getByRole("dialog", {name: "导出 PDF"});
  const error = failedDialog.getByRole("alert");
  await expect(error).toBeVisible();
  const errorColors = await error.evaluate((element) => {
    const style = getComputedStyle(element);
    return {foreground: style.color, background: style.backgroundColor};
  });
  expect(errorColors).toEqual({foreground: "rgb(239, 139, 139)", background: "rgb(40, 27, 27)"});
  const blockedExport = failedDialog.getByRole("button", {name: "生成并下载 PDF"});
  await expect(blockedExport).toBeDisabled();
  expect(await blockedExport.evaluate((element) => getComputedStyle(element).cursor)).toBe("not-allowed");
  await failedDialog.getByRole("button", {name: "关闭", exact: true}).click();
  await page.unroute(/\/pdf-export\/characters\/[^/]+\/sources(?:\?.*)?$/);
  await moreActions.locator(":scope > summary").click();

  await page.getByRole("button", {name: "切换到亮色模式"}).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect.poll(() => issuePanel.evaluate((element) => getComputedStyle(element).backgroundColor))
    .toBe("rgb(255, 255, 255)");
  const lightSelectedOption = await page.locator(".combat-designer-shell select option:checked").first().evaluate((element) => {
    const style = getComputedStyle(element);
    return {foreground: style.color, background: style.backgroundColor};
  });
  expect(lightSelectedOption).toEqual({foreground: "rgb(255, 255, 255)", background: "rgb(37, 99, 235)"});
  expect(await characterSelect.evaluate((element) => getComputedStyle(element).borderColor)).toBe("rgb(120, 134, 151)");
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({path: screenshotPath("theme-light-1024-skills.png")});
  expect(writeRequests).toEqual([]);
});
