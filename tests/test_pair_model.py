from datetime import datetime, timezone
import csv
from pathlib import Path
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from scripts import pair_model as model
from scripts.fetch_feeds import entries_from
from scripts.blind_audit import audit


class PairModelTests(unittest.TestCase):
    def test_evidence_without_exposing_body(self):
        body = " ".join("소식%d" % i for i in range(200))
        root = ET.fromstring(f"""<rss><item><title>기술 소식</title>
            <link>https://example.com/news</link><pubDate>Wed, 23 Dec 2026 00:00:00 GMT</pubDate>
            <description>{body}</description></item></rss>""")
        row = entries_from(root, dict(id="test", type="news"))[0]
        self.assertEqual(row["summary"], "")
        self.assertNotIn("소식100", str(row))
        self.assertEqual(len(row["contentSketch"]),24)
        self.assertGreater(len(set(row["contentSketch"]) & set(model.sketch(body+" 추신"))),15)

    def test_shared_text_and_conflicts(self):
        marks = model.sketch(" ".join(str(i) for i in range(200)))
        rows = [dict(title=t, id=str(i), sourceIds=[str(i)],contentSketch=marks)
                for i,t in enumerate(["상반기 신기술 자료 공개", "신기술 연구 자료 공개"])]
        def joined():
            result = model.apply_model(rows,{},[0,1],{},["",""],[],{0:[0],1:[1]})
            return result[0] is result[1]
        self.assertTrue(joined())
        rows[0]["title"] += " 1분기"
        rows[1]["title"] += " 2분기"
        self.assertFalse(joined())

    def test_frozen_holdout(self):
        def read(name):
            with Path("reports",name+".csv").open(encoding="utf8") as f:
                return list(csv.DictReader(f))
        rows = read("semantic-holdout")
        ids = {r[k] for r in rows for k in ("left","right")}
        self.assertEqual(len(ids), 240)
        self.assertFalse(ids & {r[k] for r in read("training-hours") for k in ("left","right")})
        self.assertFalse(ids & set(Path("reports/calibration-ids.txt").read_text().splitlines()))

    @patch("builtins.print")
    def test_blind_paired_metrics(self, _):
        date = datetime.now(timezone.utc).isoformat()
        rows = [dict(id=str(i),story="hidden",title="테스트 기술 공개"+str(i),publishedAt=date) for i in range(2)]
        batch = audit(rows,date,[],lambda *_:"A",baseline=[dict(id=str(i)) for i in range(2)])[0]
        self.assertEqual(batch["baseline"]["fn"],1)
        self.assertEqual(batch["metrics"]["tp"],1)
