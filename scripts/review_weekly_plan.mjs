#!/usr/bin/env node
/*
 * review_weekly_plan.mjs — 이번 주 소재 플랜(data/plans/weekly-plan.json)의 SA 후보에 1차 자동 검수 결과를 붙인다.
 * 검수 엔진은 도구들과 같은 shared/insurance-ad-review.js. 설명 42~45자·제목 15자 규격도 함께 표시한다.
 * 자동 검수는 손해보험협회·준법감시인의 심의 승인이 아니다.
 *   node scripts/review_weekly_plan.mjs [플랜 파일]
 */
import fs from "node:fs";
import vm from "node:vm";

const file = process.argv[2] || new URL("../data/plans/weekly-plan.json", import.meta.url);
const source = fs.readFileSync(new URL("../shared/insurance-ad-review.js", import.meta.url), "utf8");
const context = {};
vm.createContext(context);
vm.runInContext(source, context, { filename: "shared/insurance-ad-review.js" });
const engine = context.ModooInsuranceAdReview;
if (!engine) throw new Error("보험광고 사전검수 엔진을 불러오지 못했습니다.");

const plan = JSON.parse(fs.readFileSync(file, "utf8"));
const check = (text, field) => {
  const r = engine.review(text, { channel: "search_ad" });
  const len = [...text].length;
  const spec = field === "title" ? len <= 15 : len >= 42 && len <= 45;
  return { field, text, length: len, spec_ok: spec, status: r.status, label: r.statusLabel,
           blocking: r.generationBlocking, rules: r.findings.map(f => f.ruleId) };
};
let blocked = 0;
for (const item of plan.plan || []) {
  const sa = item.sa || {};
  sa.review = [...(sa.descriptions || []).map(d => check(d, "description")), ...(sa.title ? [check(sa.title, "title")] : [])];
  blocked += sa.review.filter(r => r.blocking || !r.spec_ok).length;
}
plan.review_engine = { verified_at: engine.verifiedAt, disclaimer: "자동 사전검수 결과이며 손해보험협회·준법감시인의 승인 또는 심의 결과가 아닙니다." };
fs.writeFileSync(file, JSON.stringify(plan, null, 1) + "\n");
console.log(`✔ SA 후보 자동 검수 · ${(plan.plan || []).length}개 담보 · 차단/규격 미달 ${blocked}건`);
