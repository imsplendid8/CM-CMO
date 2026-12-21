#!/usr/bin/env node
/*
 * capture_coverage_serp.mjs — 담보 키워드별 경쟁사 파워링크 문구 수집(PC·모바일, 텍스트만)
 *
 * 수집 키워드는 competitor_coverage.py --plan 이 정한다(상품 대표어 + 검색량 상위 담보 키워드).
 * 스크린샷은 찍지 않는다(저장소 용량) — 이미지 아카이브는 주간 capture_serp.mjs 가 맡는다.
 * 결과는 인자로 받은 파일(기본 coverage_dom.json)에 쓰고 competitor_coverage.py --ingest 가 정규화한다.
 *
 *  - 공개 검색결과의 경쟁사 광고 문구만 수집(PII 없음). 무엇을 미는지 판단하는 근거로만 쓰고 복제하지 않는다.
 *  - 실행: node scripts/capture_coverage_serp.mjs [출력 파일]   ·   ONLY=driver,hrmf  ·  DEVICES=pc
 */
import { chromium, devices } from "playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { extractPowerLinks } from "./serp_powerlink_extract.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const OUT = path.resolve(process.argv[2] || "coverage_dom.json");
const only = (process.env.ONLY || "").split(",").map(s => s.trim()).filter(Boolean);
const wanted = (process.env.DEVICES || "pc,mobile").split(",").map(s => s.trim());
// 수집일은 KST 기준(월·목 06시대 실행 = UTC 전날)
const today = new Date(Date.now() + 9 * 3600 * 1000).toISOString().slice(0, 10);

const DEVICES = {
  pc: {
    url: "https://search.naver.com/search.naver?query=",
    ctx: {
      viewport: { width: 1280, height: 1600 }, locale: "ko-KR",
      userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    },
  },
  mobile: {
    url: "https://m.search.naver.com/search.naver?query=",
    ctx: { ...devices["iPhone 13"], locale: "ko-KR" },
  },
};

async function collect(page, url) {
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
    await page.waitForTimeout(1800 + attempt * 1500);
    const ads = await extractPowerLinks(page);
    if (ads.length || attempt === 1) return ads;
  }
  return [];
}

async function main() {
  const plan = JSON.parse(execFileSync("python3", [path.join(ROOT, "scripts/competitor_coverage.py"), "--plan"], { encoding: "utf-8" }))
    .filter(p => !only.length || only.includes(p.product));
  const opts = { headless: !process.env.HEADFUL, args: ["--no-sandbox", "--disable-dev-shm-usage"] };
  const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
  if (proxy) opts.proxy = { server: proxy };
  if (process.env.PW_CHROMIUM) opts.executablePath = process.env.PW_CHROMIUM;
  const browser = await chromium.launch(opts);
  const observations = [], errors = [];
  for (const device of wanted.filter(d => DEVICES[d])) {
    const ctx = await browser.newContext({ ...DEVICES[device].ctx, ignoreHTTPSErrors: Boolean(proxy) });
    const page = await ctx.newPage();
    for (const item of plan) {
      try {
        const ads = await collect(page, DEVICES[device].url + encodeURIComponent(item.keyword));
        for (const ad of ads) observations.push({ ...item, device, date: today, ...ad });
        console.log(`✓ ${device.padEnd(6)} ${item.product.padEnd(12)} "${item.keyword}" · 광고 ${ads.length}건`);
      } catch (e) {
        errors.push({ ...item, device, error: e.message });
        console.error(`✗ ${device} ${item.product} "${item.keyword}" — ${e.message}`);
      }
      await page.waitForTimeout(800);
    }
    await ctx.close();
  }
  await browser.close();
  fs.writeFileSync(OUT, JSON.stringify({ source: "playwright-coverage-powerlink", asof: today, plan: plan.length, errors, observations }, null, 1));
  console.log(`\n${OUT} · 키워드 ${plan.length} × 기기 ${wanted.length} · 광고 ${observations.length}건 · 실패 ${errors.length}`);
  if (!observations.length) process.exitCode = 1;
}

main().catch(e => { console.error(e); process.exit(1); });
