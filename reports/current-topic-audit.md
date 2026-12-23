# Current collection topic audit

Run `git fetch origin feed-data` and `python scripts/audit_current_topics.py` to reproduce this check. The snapshot was collected on 2026-12-23 and contains 6,207 unique articles. A shared article may appear in two lists, so list totals can exceed this number.

| List | Articles | Other | Frozen test retained | Main label found | Clean labels | Relevant assigned labels |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reading | 1,213 | 137 (11.3%) | 39/40 | 35/39 | 33/39 | 47/49 |
| News | 2,200 | 8 (0.4%) | 40/40 | 35/40 | 34/40 | 45/51 |
| Economy blogs | 341 | 0 | 40/40 | 35/40 | 34/40 | 43/46 |
| Economy news | 2,454 | 9 (0.4%) | 39/40 | 35/39 | 35/39 | 42/44 |

The labels were independently written for the earlier classification review. They test regression on retained articles, not accuracy on newly arrived articles. Two labeled articles have left the retention window. The test does not turn unlabeled new articles into verified examples.

In a recent-title review, `[인사]` and `[부고]` notices inherited source defaults such as software or finance. These prefixes now produce no topic. This intentionally raises the Other count by 12 across news lists and avoids asserting an unrelated subject. Recent highlights were checked for this class of notice; the existing highlight filter excludes it. Other recent titles with broad labels remain candidates for a larger independently labeled sample.
