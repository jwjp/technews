import copy
import unittest

from scripts.classification import SECTIONS, article_topics, reclassify
from scripts.fetch_feeds import SECTION_LIMITS


class ClassificationTests(unittest.TestCase):
    def test_each_section_has_distinct_options(self):
        self.assertEqual(set(SECTIONS), set(SECTION_LIMITS))
        for section, topics in SECTIONS.items():
            self.assertEqual(len(topics), len(set(topics)))
            self.assertNotIn("기타", topics)
            self.assertEqual(article_topics("단서 없음", {"type": section}), [])

    def test_personnel_notices_do_not_inherit_source_topic(self):
        for section in ("news", "economy"):
            source = {"type": section, "topics": ["소프트웨어" if section == "news" else "금융"]}
            self.assertEqual(article_topics("[인사] 우정사업본부", source), [])
            self.assertEqual(article_topics("[부고] 증권사 임원 장인상", source), [])

    def test_section_specific_tags(self):
        for section, title, expected in [
            ("reading", "PostgreSQL 트랜잭션", "데이터·DB"),
            ("reading", "Spring Boot로 API 만들기", "백엔드"),
            ("reading", "SwiftUI 화면 구현", "모바일"),
            ("reading", "React로 웹사이트 만들기", "웹·프론트엔드"),
            ("news", "휴머노이드 로봇 첫 공급", "로봇·자동화"),
            ("news", "GPU 서버 출시", "반도체·기기"),
            ("economy-blog", "연말정산 절세 방법", "세금·연금"),
            ("economy-blog", "일본 엔화의 향방", "글로벌·원자재"),
            ("economy", "목표주가 상향", "주식"),
            ("economy", "국고채 이자율", "환율·채권"),
            ("economy", "수출 관세 논의", "무역·통상"),
        ]:
            with self.subTest(title=title):
                self.assertIn(expected, article_topics(title, {"type": section}))

    def test_editorial_context(self):
        for section, title, expected in [
            ("economy", "공공기관 지방 이전 소식에 건설주 강세", {"정책", "주식"}),
            ("economy", "수해 농가 복구비 지급", {"정책"}),
            ("economy-blog", "선물옵션 만기와 네 마녀의 날", {"주식"}),
            ("reading", "바이브 코딩 도구", {"AI"}),
            ("reading", "스캐너 SDK로 OCR 구현", {"개발", "AI"}),
            ("reading", "GitHub 계정 탈취 사건", {"보안"}),
            ("news", "던파 페스티벌 보상 개편", {"게임·콘텐츠"}),
            ("news", "플랫폼 기업 대규모 채용", {"기업·산업"}),
            ("reading", "화성 지질 지도", {"과학·사회"}),
        ]:
            with self.subTest(title=title):
                self.assertTrue(expected <= set(article_topics(title, {"type": section})))

    def test_ambiguous_words(self):
        for section, title, wrong in [
            ("reading", "도시별 해커 뉴스 모임", "보안"),
            ("news", "[PGC 통신] 한국 팀 3위", "통신·플랫폼"),
            ("news", "제네시스코텍스에이아이 서비스 공개", "자동차"),
            ("economy", "장관회의에 국장 보내는 중국", "주식"),
            ("economy", "경제공동체는 미래의 보험", "금융"),
            ("economy", "[장외시황] 공모청약 일정 변경", "부동산"),
            ("news", "AI 서비스 PC 연결 지원", "반도체·기기"),
            ("economy-blog", "등기부등본 열람료 인상", "기업·산업"),
            ("news", "과기부총리 표창 수상", "기업·산업"),
        ]:
            with self.subTest(title=title):
                self.assertNotIn(wrong, article_topics(title, {"type": section}))
        for section, title, expected in [
            ("reading", "해커 침입 분석", "보안"),
            ("news", "[PGC 통신] 한국 팀 3위", "게임·콘텐츠"),
            ("news", "통신 3사 요금 개편", "통신·플랫폼"),
            ("news", "제네시스, G90 공개", "자동차"),
            ("economy-blog", "오늘 우리 국장은?", "주식"),
            ("economy", "보험 가입 증가", "금융"),
            ("economy", "아파트 청약 경쟁률", "부동산"),
            ("economy", "[장외시황] 공모청약 일정 변경", "주식"),
            ("economy-blog", "미장에 삼각파도가 덮쳤다", "주식"),
            ("economy", "국제선 정기편 재개", "생활경제"),
            ("economy", "청년 의식한 정년연장", "정책"),
        ]:
            with self.subTest(title=title):
                self.assertIn(expected, article_topics(title, {"type": section}))

    def test_words_inside_other_words(self):
        for section, title, wrong in [
            ("economy", "스마트조끼로 돌봄 지원", "생활경제"),
            ("economy", "체중 줄여야 산다", "정책"),
            ("news", "언론사 뉴스룸 혁신", "과학·사회"),
            ("economy-blog", "코어위브 실적 정리", "부동산"),
        ]:
            with self.subTest(title=title):
                self.assertNotIn(wrong, article_topics(title, {"type": section}))

    def test_vague_cues_only_fill_gaps(self):
        # A donation is about the company, whatever it sells.
        self.assertEqual(article_topics("OO증권, 취약계층에 생필품 기탁", {"type": "economy"}), ["기업·산업"])
        # A specific source default beats a vague cue, but the general one does not.
        title = "코어위브가 빠졌다"
        self.assertEqual(article_topics(title, {"type": "economy-blog", "topics": ["부동산"]}), ["부동산"])
        self.assertEqual(article_topics(title, {"type": "economy-blog", "topics": ["경제"]}), ["주식"])

    def test_at_most_three_labels_and_incidents_stay(self):
        title = "AI 반도체 로봇 자동차 통신사 게임 해킹"
        labels = article_topics(title, {"type": "news"})
        self.assertEqual(len(labels), 3)
        self.assertIn("보안", labels)

    def test_precedence_and_no_wrapper_matches(self):
        self.assertEqual(article_topics("SwiftUI", {}, "AI", "Docker"), ["모바일"])
        self.assertEqual(article_topics("회고록", {"type": "news"}, "반도체"), ["반도체·기기"])
        self.assertEqual(article_topics("기록", {}, "", "Postgres 쿼리"), ["데이터·DB"])
        self.assertEqual(article_topics("기록", {}, "", "🔗 Read more: https://github.com/aws"), [])
        self.assertNotIn("환율·채권", article_topics("2조달러 투자", {"type": "economy"}))
        self.assertNotIn("AI", article_topics("Python re.fullmatch 예제", {}))

    def test_mixed_article_is_stable_and_keeps_identity(self):
        sources = [{"id": "t", "type": "news"}, {"id": "e", "type": "economy"}]
        article = {"id": "stable", "sourceIds": ["t", "e"], "title": "방화벽 정책 발표",
                   "firstSeenAt": "2026-12-01T00:00:00Z", "topics": ["기술"]}
        before = copy.deepcopy(article)
        reclassify([article], sources)
        self.assertEqual(article["topicsBySection"], {"news": ["보안"], "economy": ["정책"]})
        self.assertEqual(article["topics"], ["보안", "정책"])
        self.assertEqual({k: article[k] for k in before if k != "topics"},
                         {k: v for k, v in before.items() if k != "topics"})
        once = copy.deepcopy(article)
        reclassify([article], sources)
        self.assertEqual(article, once)
