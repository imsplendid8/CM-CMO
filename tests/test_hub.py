import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
HUB = (ROOT / "index.html").read_text(encoding="utf-8")


class TestHubSecurityAndFlow(unittest.TestCase):
    def test_does_not_ship_client_side_admin_password(self):
        self.assertNotIn("DEFAULT_ADMIN_HASH", HUB)
        self.assertNotIn("mf_admin_hash", HUB)
        self.assertNotIn("관리자 비밀번호", HUB)

    def test_embedded_tools_are_sandboxed(self):
        self.assertIn(
            'sandbox="allow-scripts allow-same-origin allow-forms allow-downloads"',
            HUB,
        )
        self.assertNotIn("allow-top-navigation", HUB)
        self.assertNotIn("allow-popups", HUB)

    def test_dashboard_sections_and_every_tool_reachable(self):
        # 2026-12 개편: 홈 = 데이터 기반 운영 대시보드(KPI·메인 상품 보드·할 일·뉴스·시즌·경쟁·신호) + 전체 도구
        for section in ('id="dKpis"', 'id="dBoard"', 'id="dTodo"', 'id="dNews"', 'id="dSeason"', 'id="dComp"', 'id="dSig"', 'id="dataHealth"'):
            self.assertIn(section, HUB)
        self.assertIn('class="tools-mini">${TOOLS.map(t=>`<button data-tool="${t.id}"', HUB)
        # 대시보드는 공개 데이터 파일만 읽고, 외부 링크는 http(s)만 허용
        self.assertIn('const safeUrl=u=>/^https?:', HUB)
        self.assertIn('rel="noopener noreferrer"', HUB)


if __name__ == "__main__":
    unittest.main()
