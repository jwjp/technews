import csv
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.event_score import evaluate_pairs, origin, report_pairs

from scripts.precision import incompatible
from scripts.stories import conflicts


class PrecisionTests(unittest.TestCase):
    def test_separate_audit_and_unseen_pairs(self):
        seen = set()
        for name in ("holdout", "final", "check", "release", "blind"):
            with Path(f"reports/precision-{name}.csv").open(encoding="utf8") as f:
                rows = list(csv.DictReader(f))
            pairs = [tuple(sorted((r["left"], r["right"]))) for r in rows]
            self.assertEqual(len(set(pairs)), len(rows))
            if name == "blind":
                self.assertFalse(seen.intersection(pairs))
            seen.update(pairs)
        items = [{"id": key} for key in {i for p in pairs for i in p}]
        sample = "precision-blind.csv"
        main = evaluate_pairs(items, sample, baseline=True)
        linked = evaluate_pairs(items, sample, audit=True, baseline=True)
        self.assertEqual((main["n"], main["tp"], main["fn"]), (60, 7, 11))
        self.assertEqual((linked["n"], linked["fp"]), (89, 1))
        self.assertEqual(evaluate_pairs([], sample)["n"], 0)

    def test_stages_and_award_subjects(self):
        for lead, other in [
            ("A건설 재건축 수주", "B건설 재건축 수주"),
            ("게임 출시 준비", "게임 공개"),
            ("GPT-9.2 실사용기", "GPT-9.2 공개"),
            ("GPT-9.2 출시 준비", "GPT-9.2"),
            ("노동장관, 지방이전 대화", "정부 지방이전 가속"),
            ("제조사 콘퍼런스 개최", "제조사株 상승"),
            ("[분양캘린더] 강남 등 3곳 분양", "강남 분양 개시"),
            ("[경제 칼럼] 전기차 시장", "전기차 관련 법 가결"),
            ("은행 해킹 사고 사과문", "은행 해킹 사고 발생"),
            ("지난해 제조업 이익", "2분기 제조업 이익"),
            ("공장 파이낸싱", "공장 완공"),
            ("GPU 인프라 수주", "GPU 인프라 전략 공개"),
            ("가·나·다·라 취약점", "가 취약점"),
            ("[환율전망] 강달러 부담", "강달러 부담에 환율 상승"),
            ("[위클리크립토] 지난주 디지털자산 동향 外", "디지털자산 탈취 역대 최대"),
            ("산업부 장관, 정책 발표", "산업차관, 정책 논의"),
            ("유럽 산업법 입법 대비", "유럽 산업법 가결"),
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

    def test_comparison_names_its_commit(self):
        # The stored predictions are three versions old. The report once called them the last deployment.
        self.assertIn("1995c5a", origin("precision-blind.csv", "before"))
        with patch("builtins.print") as shown:
            report_pairs([])
        text = "\n".join(" ".join(map(str, call.args)) for call in shown.call_args_list)
        self.assertIn("1995c5a", text)
        self.assertNotIn("이전 배포", text)
