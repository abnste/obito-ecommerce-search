---
name: obito-ecommerce-search
description: "Use when the user says \"今天有什么爆款玩具\", \"本周有什么爆款异动\", \"现在什么动漫有爆火趋势\", \"今天什么玩具在起量\", \"电商爆款\", or asks for 15-minute bestseller movement monitoring. Uses only China-accessible sources plus ecommerce validation, without MCP."
---

# Obito E-commerce Search

Use this skill when the user wants to:
- ask `今天有什么爆款玩具` or `本周有什么爆款异动`
- ask `现在什么动漫有爆火趋势`
- run a 15-minute recurring scan and detect bestseller movement or unusual changes
- search products across `xhs`, `taobao`, `tmall`, `jd`, `pdd`, `ali1688`, `douyin`, or `aliexpress`
- parse a product link and identify the platform plus product ID

## Canonical Script

- `scripts/obito_ecommerce_search.py`

## Workflow

1. Use `today-hot toys` for `今天有什么爆款玩具` or `今天什么玩具在起量`.
2. Use `today-hot anime` or `anime-trend` for `现在什么动漫有爆火趋势`.
3. Use `week-hot toys` or `week-hot anime` for weekly summaries, but only after the skill has already accumulated trend scans.
4. Use `monitor` when the user wants recurring hot-item anomaly detection. The first run creates a baseline snapshot; later runs compare against it.
5. Use `search` only for manual keyword validation or product drill-down.
6. Use `parse-link` when the user gives a Taobao, Tmall, 1688, XHS, JD, PDD, Douyin, or AliExpress URL.
7. Use `health` if search results look suspicious and you need to verify the public API state first.

## Commands

```bash
python3 scripts/obito_ecommerce_search.py today-hot toys --platform taobao --platform xhs
python3 scripts/obito_ecommerce_search.py anime-trend --platform taobao --platform xhs
python3 scripts/obito_ecommerce_search.py week-hot toys
python3 scripts/obito_ecommerce_search.py monitor "会叫会走小猫" --platform taobao --page-size 10 --top-n 10 --only-alerts
python3 scripts/obito_ecommerce_search.py search "仿真猫玩具" --platform taobao --platform xhs --page-size 8
```

## Domestic Sources

- `微博热搜`
- `百度热榜`
- current ecommerce validation through the existing product search API

Do not add sources that are commonly inaccessible from China or unstable in domestic network conditions.

## Trend Workflow

- For `today-hot toys`, start from domestic hot topics and general toy category seeds, then validate them in ecommerce search.
- For `anime-trend`, only keep topics that look like anime/IP terms, then validate whether their `周边/玩具` demand already appears in ecommerce search.
- If the user does not specify platforms, default to `taobao` for speed and stability. Add `xhs` manually when you explicitly want content-platform overlap.
- For `week-hot`, rely on saved local trend scan history under `state/trend_scans`.
- If there is not enough scan history yet, report that directly instead of faking a weekly answer.

## Monitoring Workflow

- Run `monitor` every 15 minutes with the same keyword and the same platform set.
- First run: baseline only, no anomaly judgment.
- Later runs: watch for `new_entries`, `rank_up`, `price_down`, `price_up`, `missing_entries`, and platform total changes.
- Use a fixed `--state-key` if the same keyword might be tracked in different contexts.
- `--only-alerts` is the default-friendly mode for automation or repeated polling.

## Rules

- Normalize `xiaohongshu` and `rednote` to `xhs`.
- Prefer `today-hot`, `week-hot`, and `anime-trend` over raw `search` when the user asks about `今天`, `本周`, `现在`, or `趋势`.
- Do not promise exact platform sales rankings. This skill estimates trend strength from domestic hot sources plus ecommerce validation.
- If the user asks for recurring hotspot detection, prefer `monitor` over `search`.
