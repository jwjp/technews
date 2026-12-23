import unittest
from unittest.mock import patch

from scripts.events import normalize, phase
from scripts.stories import assign_stories, conflicts


class EventTests(unittest.TestCase):
    def test_conflicting_reports(self):
        for left, right in [
            ("코스피 5000선 장중", "코스피 5000선 마감"),
            ("신림4구역 뉴타운", "이문4구역 뉴타운"),
            ("아우디 평가 1등급", "볼보 평가 5등급"),
            ("실손보험료 인상", "실손보험료 줄일 방법은"),
        ]:
            self.assertTrue(conflicts(left, right))

    @patch.dict("os.environ", {"EVENT_VECTORS": "0"})
    def test_local_fallback(self):
        rows = [dict(id=str(i), title=title, sourceIds=[str(i)], publishedAt="2026-12-21T01:00:00Z")
                for i, title in enumerate(["스페이스X 스타십 발사 전체 회수 재도전",
                                           "스페이스엑스 로켓 회수 성공 세계 최초",
                                           "스페이스X 투자자에게 피소 손해배상 청구"])]
        assign_stories(rows, [dict(id=str(i), type="news") for i in range(3)])
        self.assertEqual(rows[0]["story"], rows[1]["story"])
        self.assertNotIn("story", rows[2])
        self.assertEqual(phase(rows[0]["title"]), "계획")
        self.assertEqual(phase(rows[1]["title"]), "결과")
        self.assertEqual(normalize("한국은행 1.5조원"), normalize("한은 15,000억원"))
