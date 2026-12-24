import unittest

from scripts.precision import incompatible
from scripts.stories import conflicts


class PrecisionTests(unittest.TestCase):
    def test_stages_and_award_subjects(self):
        for lead, other in [
            ("신규 공항 건설 보조금 최종 승인", "신규 공항 건설 입찰 시작"),
            ("올해의 혁신상 시상식 개최", "가나다, 올해의 혁신상 수상"),
            ("[올해의 기술대상] 유리 대상 수상", "[올해의 기술대상] 바다 대상 수상"),
            ("코스피 5200.25 마감", "코스닥 718.32 마감"),
        ]:
            self.assertTrue(conflicts(lead, other))
            self.assertTrue(conflicts(other, lead))

    def test_same_reports_stay_together(self):
        for lead, other in [
            ("기술상 시상식 개최", "기술상 시상식 열려"),
            ("코스닥 718.32 마감", "코스닥 718.32에 거래 마쳐"),
            ("미래건설그룹, 우수협력사 시상식 개최", "미래건설그룹, 우수협력사 25곳 선정"),
            ("새 공항 입찰 공고", "새 공항 입찰 개시"),
        ]:
            self.assertFalse(incompatible(lead, other))
