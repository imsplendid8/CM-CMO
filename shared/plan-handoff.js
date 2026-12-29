/* 이번 주 소재 플랜 → 도구 이동(SA 소재·파워콘텐츠).
 * 대시보드 플랜 카드의 링크(?product=<상품키>&coverage=<담보>)로 열리면
 * data/plans/weekly-plan.json에서 해당 담보를 찾아 도구 상단에 근거·초안을 보여 준다.
 * SA 초안·자동 검수 결과는 1차 후보일 뿐 심의 승인이 아니다. 외부 호출 없음(같은 출처 정적 파일만).
 */
(function () {
  "use strict";
  const PLAN_URL = "data/plans/weekly-plan.json";
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  let params;
  try { params = new URLSearchParams(location.search); } catch (_) { params = new URLSearchParams(); }
  const product = (params.get("product") || "").trim();
  const coverage = (params.get("coverage") || "").trim();
  const api = { product, coverage, item: null, ready: null };

  function copy(text, btn) {
    const done = () => { if (btn) { const t = btn.textContent; btn.textContent = "복사됨"; setTimeout(() => { btn.textContent = t; }, 1200); } };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, done);
    else done();
  }

  function banner(item, plan, mode) {
    const k = item.keywords || {};
    const sa = item.sa || {};
    const rv = sa.review || [];
    const tag = (r) => (r ? `<em class="ph-tag${r.blocking || !r.spec_ok ? " bad" : ""}">${esc(r.spec_ok ? r.label : "규격 미달")} · ${esc(r.length)}자</em>` : "");
    const line = (text, r) => `<div class="ph-line"><span>${esc(text)}</span>${tag(r)}<button type="button" class="ph-copy" data-ph-copy="${esc(text)}">복사</button></div>`;
    const descs = rv.filter((r) => r.field === "description");
    const saHtml = sa.title ? `<div class="ph-block"><b>SA 초안</b>${line(sa.title, rv.find((r) => r.field === "title"))}${(sa.descriptions || []).map((d, i) => line(d, descs[i])).join("")}</div>` : "";
    const pc = item.powercontent || {};
    const pcHtml = pc.title ? `<div class="ph-block"><b>파워콘텐츠 주제</b>${line(pc.title)}</div>` : "";
    const el = document.createElement("section");
    el.className = "ph-banner";
    el.setAttribute("aria-label", "이번 주 소재 플랜에서 넘어온 담보");
    el.innerHTML = `<div class="ph-head"><b>📋 이번 주 소재 플랜 ${esc(item.rank)}위 · ${esc(item.product_name)} · ${esc(item.coverage)}</b>`
      + `<span>${esc(plan.week || "")} 주 · ${esc(item.score)}점</span><button type="button" class="ph-close" aria-label="닫기">×</button></div>`
      + `<div class="ph-meta">수요 ${esc(item.demand_note || item.demand_status)} · 경쟁 ${esc((item.competition || {}).state || "")}${item.season ? " · " + esc(item.season) : ""}</div>`
      + `<div class="ph-meta"><b>키워드</b> ${esc([...(k.main || []).slice(0, 5), ...(k.rising || []).map((x) => x + "↑")].join(", "))}</div>`
      + `<div class="ph-meta"><b>소구</b> ${esc(item.angle || "")}</div>`
      + (mode === "pc" ? pcHtml + saHtml : saHtml + pcHtml)
      + `<div class="ph-note">자동 검수는 심의 승인이 아닙니다 — 최신 상품자료·약관·준법감시인·손해보험협회 심의 후 집행. 검색량·입찰가는 광고 플랫폼에서 확정.</div>`;
    el.addEventListener("click", (e) => {
      const c = e.target.closest("[data-ph-copy]");
      if (c) copy(c.getAttribute("data-ph-copy"), c);
      if (e.target.closest(".ph-close")) el.remove();
    });
    return el;
  }

  function style() {
    if (document.getElementById("ph-style")) return;
    const s = document.createElement("style");
    s.id = "ph-style";
    s.textContent = ".content.ph-host{padding-bottom:0!important}.ph-banner{border:1px solid var(--brand,#3b5bdb);background:var(--brand-50,#f3f6ff);border-radius:12px;padding:12px 14px;margin:0;font-size:13px;line-height:1.5;color:var(--ink,#111)}"
      + ".ph-head{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.ph-head span{color:var(--muted,#666);font-size:12px}.ph-close{margin-left:auto;border:0;background:none;font-size:18px;cursor:pointer;color:var(--muted,#666)}"
      + ".ph-meta{margin-top:4px;color:var(--ink-2,#333)}.ph-block{margin-top:8px}.ph-line{display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:3px}"
      + ".ph-tag{font-style:normal;font-size:11px;padding:1px 6px;border-radius:6px;background:var(--surface-2,#eee);color:var(--muted,#555)}.ph-tag.bad{background:var(--bad-bg,#fde2e2)}"
      + ".ph-copy{border:1px solid var(--line,#ddd);background:var(--surface,#fff);border-radius:6px;font-size:11px;padding:1px 8px;cursor:pointer}.ph-note{margin-top:8px;font-size:11px;color:var(--muted,#666)}";
    document.head.appendChild(s);
  }

  /* mode: "sa" | "pc", target: 배너를 넣을 컨테이너 선택자 */
  api.mount = function (mode, target) {
    if (!product || !coverage) { api.ready = Promise.resolve(null); return api.ready; }
    api.ready = fetch(PLAN_URL, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((plan) => {
        const item = plan && (plan.plan || []).find((p) => p.product === product && p.coverage === coverage);
        if (!item) return null;
        api.item = item;
        const host = document.querySelector(target) || document.querySelector("main") || document.body;
        host.hidden = false;
        style();
        host.insertBefore(banner(item, plan, mode), host.firstChild);
        return item;
      })
      .catch(() => null);
    return api.ready;
  };

  globalThis.ModooPlanHandoff = api;
})();
