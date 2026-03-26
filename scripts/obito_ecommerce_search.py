#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

API_BASE = "https://api.shopmeagent.com"
DEFAULT_TIMEOUT = 45
MAX_TITLE_WIDTH = 110
USER_AGENT = "obito-ecommerce-search/1.0"
SNAPSHOT_VERSION = 1
SKILL_ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = SKILL_ROOT / "state" / "monitors"
TREND_STATE_DIR = SKILL_ROOT / "state" / "trend_scans"
WEIBO_HOT_URL = "https://weibo.com/ajax/side/hotSearch"
BAIDU_REALTIME_URL = "https://top.baidu.com/board?tab=realtime"

TOY_DISCOVERY_SEEDS = [
    "盲盒",
    "手办",
    "毛绒玩具",
    "积木",
    "谷子",
    "卡牌",
]

TOY_TITLE_HINTS = [
    "玩具",
    "盲盒",
    "手办",
    "毛绒",
    "积木",
    "谷子",
    "卡牌",
    "摆件",
    "模型",
    "公仔",
    "周边",
]

ANIME_HINTS = [
    "动漫",
    "动画",
    "番",
    "二次元",
    "剧场版",
    "国漫",
    "日漫",
    "新番",
    "角色",
    "声优",
    "漫画",
]

ENTERTAINMENT_HINTS = [
    "动画",
    "动漫",
    "剧场版",
    "电影",
    "电视剧",
    "综艺",
    "游戏",
    "角色",
    "联动",
    "国漫",
    "日漫",
    "漫画",
    "IP",
]

TREND_STOPWORDS = {
    "情况说明",
    "发布情况说明",
    "再次回应",
    "回应",
    "发布",
    "今天",
    "本周",
    "实时热点",
}

PLATFORM_ALIASES = {
    "xhs": "xhs",
    "xiaohongshu": "xhs",
    "rednote": "xhs",
    "taobao": "taobao",
    "tb": "taobao",
    "tmall": "tmall",
    "jd": "jd",
    "jingdong": "jd",
    "pdd": "pdd",
    "pinduoduo": "pdd",
    "1688": "ali1688",
    "ali1688": "ali1688",
    "alibaba": "ali1688",
    "aliexpress": "aliexpress",
    "ae": "aliexpress",
    "douyin": "douyin",
    "dy": "douyin",
}


class ApiError(RuntimeError):
    pass


def normalize_platform(value: str) -> str:
    key = value.strip().lower()
    if not key:
        raise ValueError("Platform cannot be empty")
    if key not in PLATFORM_ALIASES:
        supported = ", ".join(sorted(set(PLATFORM_ALIASES.values())))
        raise ValueError(f"Unsupported platform '{value}'. Supported: {supported}")
    return PLATFORM_ALIASES[key]


def normalize_platforms(values: Optional[Sequence[str]]) -> List[str]:
    if not values:
        return []
    normalized: List[str] = []
    for raw_value in values:
        for part in raw_value.split(","):
            part = part.strip()
            if not part:
                continue
            platform = normalize_platform(part)
            if platform not in normalized:
                normalized.append(platform)
    return normalized


def make_headers() -> Dict[str, str]:
    device_id = f"local-skill-{int(time.time())}"
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "X-Platform": "web",
        "x-device-id": device_id,
    }


def perform_request(
    method: str,
    target: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = DEFAULT_TIMEOUT,
    extra_headers: Optional[Dict[str, str]] = None,
) -> str:
    if target.startswith("http://") or target.startswith("https://"):
        url = target
    else:
        url = urllib.parse.urljoin(API_BASE, target)
    if params:
        query = urllib.parse.urlencode(
            [(key, value) for key, value in params.items() if value is not None],
            doseq=True,
        )
        url = f"{url}?{query}"

    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    headers = make_headers()
    if extra_headers:
        headers.update(extra_headers)

    request = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise ApiError(f"HTTP {exc.code} for {url}: {body}") from exc
    except urllib.error.URLError as exc:
        raise ApiError(f"Network error for {url}: {exc}") from exc
    except socket.timeout as exc:
        raise ApiError(f"Timeout for {url}") from exc


def request_json(
    method: str,
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = DEFAULT_TIMEOUT,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    body = perform_request(
        method,
        path,
        params=params,
        payload=payload,
        timeout=timeout,
        extra_headers=extra_headers,
    )
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise ApiError(f"Invalid JSON response from {path}: {body[:500]}") from exc


def request_text(
    method: str,
    target: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    timeout: int = DEFAULT_TIMEOUT,
    extra_headers: Optional[Dict[str, str]] = None,
) -> str:
    return perform_request(
        method,
        target,
        params=params,
        timeout=timeout,
        extra_headers=extra_headers,
    )


def extract_url(text: str) -> str:
    text = (text or "").strip()
    match = re.search(r"(https?://[\w\-._~:/?#\[\]@!$&'()*+,;=%]+)", text, flags=re.IGNORECASE)
    if match:
        text = match.group(1)
    return text.rstrip(")]}，。！？!?,.;：:\"'、")


def ensure_url_scheme(url: str) -> str:
    if re.match(r"^https?://", url, flags=re.IGNORECASE):
        return url
    if url.startswith("www."):
        return f"https://{url}"
    return url


def resolve_final_url(url: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    candidate = ensure_url_scheme(extract_url(url))
    if not candidate:
        raise ValueError("URL is empty")

    methods = ("HEAD", "GET")
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
    }

    for method in methods:
        request = urllib.request.Request(candidate, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.geturl()
        except urllib.error.HTTPError as exc:
            if exc.geturl():
                return exc.geturl()
            if method == "HEAD" and exc.code in {400, 403, 405}:
                continue
            break
        except urllib.error.URLError:
            if method == "HEAD":
                continue
            break
    return candidate


def detect_platform(parsed: urllib.parse.ParseResult) -> str:
    host = parsed.netloc.lower()
    path = parsed.path.lower()

    if "/product/" in path:
        match = re.search(r"/product/([^/]+)/", path)
        if match:
            token = match.group(1)
            if token in PLATFORM_ALIASES:
                return normalize_platform(token)
            if token in {"xiaohongshu"}:
                return "xhs"

    if any(domain in host for domain in ("xiaohongshu.com", "xhslink.com")):
        return "xhs"
    if "tmall.com" in host:
        return "tmall"
    if any(domain in host for domain in ("taobao.com", "tb.cn", "e.tb.cn", "m.tb.cn")):
        return "taobao"
    if "1688.com" in host:
        return "ali1688"
    if "aliexpress.com" in host:
        return "aliexpress"
    if "jd.com" in host:
        return "jd"
    if any(domain in host for domain in ("yangkeduo.com", "pinduoduo.com")):
        return "pdd"
    if "douyin.com" in host:
        return "douyin"
    return "unknown"


def first_non_empty(*values: Any) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def extract_product_id(parsed: urllib.parse.ParseResult, platform: str) -> str:
    query = urllib.parse.parse_qs(parsed.query)
    path = parsed.path

    if platform in {"taobao", "tmall"}:
        for key in ("id", "item_id"):
            if query.get(key):
                return query[key][0]
        match = re.search(r"/i(\d+)\.htm", path)
        if match:
            return match.group(1)

    if platform == "ali1688":
        for key in ("offerId", "id"):
            if query.get(key):
                return query[key][0]
        match = re.search(r"/offer/(\d+)\.html", path)
        if match:
            return match.group(1)

    if platform == "aliexpress":
        match = re.search(r"/item/(\d+)\.html", path)
        if match:
            return match.group(1)

    if platform == "jd":
        if query.get("sku"):
            return query["sku"][0]
        match = re.search(r"/(\d+)\.html", path)
        if match:
            return match.group(1)

    if platform == "pdd":
        for key in ("goods_id", "goodsId"):
            if query.get(key):
                return query[key][0]

    if platform == "douyin":
        for key in ("id", "product_id"):
            if query.get(key):
                return query[key][0]
        match = re.search(r"/goods/([A-Za-z0-9]+)", path)
        if match:
            return match.group(1)

    if platform == "xhs":
        for key in ("noteId", "item_id", "goods_id", "id"):
            if query.get(key):
                return query[key][0]
        for pattern in (
            r"/explore/([A-Za-z0-9]+)",
            r"/discovery/item/([A-Za-z0-9]+)",
            r"/goods-detail/([A-Za-z0-9]+)",
            r"/item/([A-Za-z0-9]+)",
        ):
            match = re.search(pattern, path)
            if match:
                return match.group(1)

    match = re.search(r"/product/[^/]+/([^/?#]+)", path)
    if match:
        return match.group(1)

    return ""


def parse_product_link(url: str, *, resolve_redirects: bool = True, timeout: int = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    original_url = extract_url(url)
    final_url = resolve_final_url(original_url, timeout=timeout) if resolve_redirects else ensure_url_scheme(original_url)
    parsed = urllib.parse.urlparse(final_url)
    platform = detect_platform(parsed)
    product_id = extract_product_id(parsed, platform)

    return {
        "original_url": original_url,
        "final_url": final_url,
        "platform": platform,
        "product_id": product_id,
        "query": urllib.parse.parse_qs(parsed.query),
        "path": parsed.path,
    }


def build_filters(
    *,
    platform: Optional[str] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
) -> Dict[str, Any]:
    filters: Dict[str, Any] = {}
    if platform:
        filters["platform"] = platform
    if min_price is not None:
        filters["min_price"] = min_price
    if max_price is not None:
        filters["max_price"] = max_price
    return filters


def hybrid_search(
    keyword: str,
    *,
    page: int,
    page_size: int,
    platform: Optional[str] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "keyword": keyword,
        "page": page,
        "page_size": page_size,
    }
    filters = build_filters(platform=platform, min_price=min_price, max_price=max_price)
    if filters:
        payload["filters"] = filters
    return request_json("POST", "/api/search/hybrid", payload=payload, timeout=timeout)


def simple_search(keyword: str, *, page: int, page_size: int, timeout: int = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    return request_json(
        "GET",
        "/api/search/simple",
        params={"q": keyword, "page": page, "size": page_size},
        timeout=timeout,
    )


def health_check(timeout: int = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    return request_json("GET", "/api/search/health", timeout=timeout)


def ensure_trend_state_dir(domain: Optional[str] = None) -> Path:
    base_dir = TREND_STATE_DIR
    if domain:
        base_dir = base_dir / slugify(domain)
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir


def normalize_trend_word(word: str) -> str:
    text = (word or "").strip()
    text = text.replace("#", "").replace("【", "").replace("】", "")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def fetch_weibo_hot(limit: int, timeout: int = DEFAULT_TIMEOUT) -> List[Dict[str, Any]]:
    payload = request_json(
        "GET",
        WEIBO_HOT_URL,
        timeout=timeout,
        extra_headers={
            "Referer": "https://weibo.com",
            "User-Agent": "Mozilla/5.0",
        },
    )
    realtime = payload.get("data", {}).get("realtime", []) or []
    entries = []
    for index, item in enumerate(realtime[:limit], start=1):
        word = normalize_trend_word(first_non_empty(item.get("word")))
        if not word:
            continue
        entries.append(
            {
                "source": "weibo",
                "rank": int(item.get("realpos") or item.get("rank") or index),
                "word": word,
                "heat": item.get("num"),
                "raw": item,
            }
        )
    return entries


def fetch_baidu_realtime(limit: int, timeout: int = DEFAULT_TIMEOUT) -> List[Dict[str, Any]]:
    html = request_text(
        "GET",
        BAIDU_REALTIME_URL,
        timeout=timeout,
        extra_headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://top.baidu.com/",
        },
    )
    words = re.findall(r'"word":"([^"]+)"', html)
    deduped: List[str] = []
    for word in words:
        normalized = normalize_trend_word(word)
        if normalized and normalized not in deduped:
            deduped.append(normalized)
        if len(deduped) >= limit:
            break
    entries = []
    for index, word in enumerate(deduped, start=1):
        entries.append(
            {
                "source": "baidu",
                "rank": index,
                "word": word,
                "heat": None,
                "raw": {"word": word},
            }
        )
    return entries


def collect_domestic_trends(limit_per_source: int, timeout: int = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    weibo = fetch_weibo_hot(limit_per_source, timeout=timeout)
    baidu = fetch_baidu_realtime(limit_per_source, timeout=timeout)
    merged: Dict[str, Dict[str, Any]] = {}
    for entry in weibo + baidu:
        word = entry["word"]
        record = merged.setdefault(
            word,
            {
                "word": word,
                "sources": [],
                "source_ranks": {},
                "heat_values": {},
                "trend_score": 0.0,
            },
        )
        record["sources"].append(entry["source"])
        record["source_ranks"][entry["source"]] = entry["rank"]
        if entry.get("heat") is not None:
            record["heat_values"][entry["source"]] = entry["heat"]
        source_weight = 1.2 if entry["source"] == "weibo" else 1.0
        rank_score = max(limit_per_source - entry["rank"] + 1, 1) / max(limit_per_source, 1)
        record["trend_score"] += source_weight * rank_score

    ranked = sorted(merged.values(), key=lambda item: (-item["trend_score"], item["word"]))
    return {
        "collected_at_iso": utc_now_iso(),
        "sources": {
            "weibo": weibo,
            "baidu": baidu,
        },
        "merged": ranked,
    }


def is_anime_like_term(term: str) -> bool:
    text = normalize_trend_word(term)
    if not text or text in TREND_STOPWORDS:
        return False
    if "《" in text and "》" in text:
        return True
    return any(hint in text for hint in ANIME_HINTS)


def looks_like_hot_ip(term: str) -> bool:
    text = normalize_trend_word(term)
    if not text or text in TREND_STOPWORDS:
        return False
    if is_anime_like_term(text):
        return True
    if "《" in text and "》" in text:
        return True
    if any(hint in text for hint in ENTERTAINMENT_HINTS):
        return True
    return False


def search_response_total(response: Dict[str, Any]) -> int:
    data = response.get("data", {})
    total = data.get("total")
    if isinstance(total, int):
        return total
    platform_summaries = data.get("platform_summaries") or {}
    computed_total = 0
    for summary in platform_summaries.values():
        value = summary.get("total")
        if isinstance(value, int):
            computed_total += value
    return computed_total


def safe_search_with_platform_fanout(
    keyword: str,
    *,
    platforms: Sequence[str],
    page_size: int,
    timeout: int,
) -> Dict[str, Any]:
    try:
        return search_with_platform_fanout(
            keyword,
            platforms=platforms,
            page=1,
            page_size=page_size,
            min_price=None,
            max_price=None,
            timeout=min(timeout, 12),
        )
    except Exception:
        return {
            "status": "error",
            "message": "search_timeout_or_error",
            "data": {
                "goods_list": [],
                "total": 0,
                "has_more": False,
                "platform_summaries": {},
            },
        }


def count_toy_matches(items: Sequence[Dict[str, Any]]) -> int:
    count = 0
    for item in items:
        normalized = normalize_item(item)
        title = normalized["title"]
        if any(hint in title for hint in TOY_TITLE_HINTS):
            count += 1
    return count


def build_trend_candidate(
    label: str,
    query: str,
    response: Dict[str, Any],
    *,
    trend_word: Optional[str] = None,
    trend_score: float = 0.0,
    source_ranks: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    data = response.get("data", {})
    items = data.get("goods_list", [])
    total = search_response_total(response)
    toy_matches = count_toy_matches(items)
    sample_items = [normalize_item(item) for item in items[:3]]
    ecommerce_score = math.log1p(max(total, 0)) + toy_matches * 1.2
    score = round(trend_score * 2.0 + ecommerce_score, 3)
    return {
        "label": label,
        "query": query,
        "trend_word": trend_word or label,
        "trend_score": round(trend_score, 3),
        "source_ranks": source_ranks or {},
        "ecommerce_total": total,
        "toy_match_count": toy_matches,
        "score": score,
        "sample_items": sample_items,
    }


def build_today_hot_toys(
    *,
    platforms: Sequence[str],
    timeout: int,
    page_size: int,
    trend_limit: int,
) -> Dict[str, Any]:
    trend_snapshot = collect_domestic_trends(trend_limit, timeout=timeout)
    merged = trend_snapshot["merged"]
    hot_ip_terms = [item for item in merged if looks_like_hot_ip(item["word"])]

    candidates: List[Dict[str, Any]] = []
    seen_queries: set[str] = set()

    for seed in TOY_DISCOVERY_SEEDS[:3]:
        response = safe_search_with_platform_fanout(
            seed,
            platforms=platforms,
            page_size=page_size,
            timeout=timeout,
        )
        candidates.append(build_trend_candidate(seed, seed, response))
        seen_queries.add(seed)

    for item in hot_ip_terms[:2]:
        query = f"{item['word']} 周边"
        if query in seen_queries:
            continue
        response = safe_search_with_platform_fanout(
            query,
            platforms=platforms,
            page_size=page_size,
            timeout=timeout,
        )
        candidates.append(
            build_trend_candidate(
                item["word"],
                query,
                response,
                trend_word=item["word"],
                trend_score=item["trend_score"],
                source_ranks=item["source_ranks"],
            )
        )
        seen_queries.add(query)

    ranked = sorted(
        candidates,
        key=lambda item: (
            -item["score"],
            -item["toy_match_count"],
            -item["ecommerce_total"],
            item["query"],
        ),
    )
    return {
        "domain": "toys",
        "collected_at_iso": trend_snapshot["collected_at_iso"],
        "requested_platforms": list(platforms),
        "trend_snapshot": trend_snapshot,
        "candidates": ranked[:6],
    }


def build_anime_trends(
    *,
    platforms: Sequence[str],
    timeout: int,
    page_size: int,
    trend_limit: int,
) -> Dict[str, Any]:
    trend_snapshot = collect_domestic_trends(trend_limit, timeout=timeout)
    merged = trend_snapshot["merged"]
    anime_terms = [item for item in merged if is_anime_like_term(item["word"])]

    candidates: List[Dict[str, Any]] = []
    for item in anime_terms[:4]:
        query = f"{item['word']} 周边"
        response = safe_search_with_platform_fanout(
            query,
            platforms=platforms,
            page_size=page_size,
            timeout=timeout,
        )
        candidates.append(
            build_trend_candidate(
                item["word"],
                query,
                response,
                trend_word=item["word"],
                trend_score=item["trend_score"],
                source_ranks=item["source_ranks"],
            )
        )

    ranked = sorted(
        candidates,
        key=lambda item: (-item["trend_score"], -item["ecommerce_total"], item["query"]),
    )
    return {
        "domain": "anime",
        "collected_at_iso": trend_snapshot["collected_at_iso"],
        "requested_platforms": list(platforms),
        "trend_snapshot": trend_snapshot,
        "candidates": ranked[:6],
    }


def save_trend_scan(snapshot: Dict[str, Any]) -> str:
    domain = snapshot["domain"]
    domain_dir = ensure_trend_state_dir(domain)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    digest = hashlib.sha1(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    path = domain_dir / f"{timestamp}-{digest}.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def load_recent_trend_scans(domain: str, since_days: int) -> List[Dict[str, Any]]:
    domain_dir = ensure_trend_state_dir(domain)
    now = time.time()
    scans: List[Dict[str, Any]] = []
    for path in sorted(domain_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        collected = payload.get("collected_at_iso")
        if not collected:
            continue
        try:
            epoch = datetime.strptime(collected, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        if now - epoch <= since_days * 86400:
            payload["_path"] = str(path)
            scans.append(payload)
    return scans


def summarize_week_hot(domain: str, scans: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    term_map: Dict[str, Dict[str, Any]] = {}
    for scan in scans:
        for candidate in scan.get("candidates", []):
            key = candidate["query"]
            record = term_map.setdefault(
                key,
                {
                    "query": candidate["query"],
                    "label": candidate["label"],
                    "occurrences": 0,
                    "first_seen": scan["collected_at_iso"],
                    "last_seen": scan["collected_at_iso"],
                    "scores": [],
                    "totals": [],
                    "toy_match_counts": [],
                    "latest": candidate,
                },
            )
            record["occurrences"] += 1
            record["last_seen"] = scan["collected_at_iso"]
            record["scores"].append(candidate["score"])
            record["totals"].append(candidate["ecommerce_total"])
            record["toy_match_counts"].append(candidate["toy_match_count"])
            record["latest"] = candidate

    ranked = []
    for record in term_map.values():
        avg_score = sum(record["scores"]) / len(record["scores"])
        avg_total = sum(record["totals"]) / len(record["totals"])
        avg_toy_matches = sum(record["toy_match_counts"]) / len(record["toy_match_counts"])
        if avg_total < 20 and avg_toy_matches < 1:
            continue
        ranked.append(
            {
                "query": record["query"],
                "label": record["label"],
                "occurrences": record["occurrences"],
                "first_seen": record["first_seen"],
                "last_seen": record["last_seen"],
                "avg_score": round(avg_score, 3),
                "avg_total": round(avg_total, 2),
                "avg_toy_matches": round(avg_toy_matches, 2),
                "latest": record["latest"],
            }
        )
    ranked.sort(key=lambda item: (-item["occurrences"], -item["avg_score"], -item["avg_total"], item["query"]))
    return {
        "domain": domain,
        "scan_count": len(scans),
        "top_terms": ranked[:8],
    }


def print_today_hot_report(report: Dict[str, Any]) -> None:
    print("status: success")
    print(f"domain: {report['domain']}")
    print(f"collected_at: {report['collected_at_iso']}")
    requested_platforms = report.get("requested_platforms") or []
    if requested_platforms:
        print(f"requested_platforms: {', '.join(requested_platforms)}")
    print(f"candidates: {len(report.get('candidates', []))}")
    for index, candidate in enumerate(report.get("candidates", []), start=1):
        source_desc = ", ".join(f"{source}#{rank}" for source, rank in sorted(candidate.get("source_ranks", {}).items()))
        print(
            f"{index:02d}. {candidate['label']} | query={candidate['query']} | score={candidate['score']} | "
            f"ecom_total={candidate['ecommerce_total']} | toy_matches={candidate['toy_match_count']}"
        )
        if source_desc:
            print(f"    trend_sources: {source_desc}")
        for item in candidate.get("sample_items", [])[:2]:
            label = item["platform"] or item["requested_platform"] or "unknown"
            print(f"    - [{label}] {shorten(item['title'], 80)} | price={item['price']}")
            if item.get("url"):
                print(f"      {item['url']}")


def print_week_hot_report(report: Dict[str, Any]) -> None:
    print("status: success")
    print(f"domain: {report['domain']}")
    print(f"scan_count: {report['scan_count']}")
    if report["scan_count"] < 2:
        print("insufficient_history: true")
        return
    for index, item in enumerate(report.get("top_terms", []), start=1):
        print(
            f"{index:02d}. {item['label']} | query={item['query']} | occurrences={item['occurrences']} | "
            f"avg_score={item['avg_score']} | avg_total={item['avg_total']}"
        )
        latest = item.get("latest", {})
        for sample in latest.get("sample_items", [])[:2]:
            label = sample["platform"] or sample["requested_platform"] or "unknown"
            print(f"    - [{label}] {shorten(sample['title'], 80)} | price={sample['price']}")
            if sample.get("url"):
                print(f"      {sample['url']}")
def utc_now_iso(epoch: Optional[float] = None) -> str:
    timestamp = time.time() if epoch is None else epoch
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return slug[:80]


def default_monitor_key(keyword: str, platforms: Sequence[str]) -> str:
    platform_part = "-".join(platforms) if platforms else "all"
    digest = hashlib.sha1(f"{keyword}|{platform_part}".encode("utf-8")).hexdigest()[:10]
    slug = slugify(keyword) or "monitor"
    return f"{slug}-{platform_part}-{digest}"


def state_file_for_key(monitor_key: str) -> Path:
    safe_key = slugify(monitor_key)
    if not safe_key:
        safe_key = hashlib.sha1(monitor_key.encode("utf-8")).hexdigest()[:16]
    return STATE_DIR / f"{safe_key}.json"


def ensure_state_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def parse_price_number(value: Any) -> Optional[float]:
    text = first_non_empty(value)
    if not text:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def build_item_uid(item: Dict[str, Any]) -> str:
    normalized = normalize_item(item)
    platform = normalized["platform"] or normalized["requested_platform"] or "unknown"
    product_id = normalized["product_id"]
    if product_id:
        return f"{platform}:{product_id}"
    if normalized["url"]:
        digest = hashlib.sha1(normalized["url"].encode("utf-8")).hexdigest()[:16]
        return f"{platform}:url:{digest}"
    digest = hashlib.sha1(normalized["title"].encode("utf-8")).hexdigest()[:16]
    return f"{platform}:title:{digest}"


def build_snapshot(
    response: Dict[str, Any],
    *,
    monitor_key: str,
    keyword: str,
    requested_platforms: Sequence[str],
    page: int,
    page_size: int,
    top_n: int,
) -> Dict[str, Any]:
    data = response.get("data", {})
    goods_list = data.get("goods_list", [])
    monitored_items = []

    for rank, item in enumerate(goods_list[:top_n], start=1):
        normalized = normalize_item(item)
        monitored_items.append(
            {
                "uid": build_item_uid(item),
                "rank": rank,
                "platform": normalized["platform"],
                "requested_platform": normalized["requested_platform"],
                "product_id": normalized["product_id"],
                "title": normalized["title"],
                "price": parse_price_number(normalized["price"]),
                "price_raw": normalized["price"],
                "original_price": parse_price_number(normalized["original_price"]),
                "original_price_raw": normalized["original_price"],
                "sales": normalized["sales"],
                "shop_name": normalized["shop_name"],
                "url": normalized["url"],
                "source": normalized["source"],
            }
        )

    collected_at = time.time()
    return {
        "version": SNAPSHOT_VERSION,
        "monitor_key": monitor_key,
        "keyword": keyword,
        "requested_platforms": list(requested_platforms),
        "page": page,
        "page_size": page_size,
        "top_n": top_n,
        "collected_at_epoch": collected_at,
        "collected_at_iso": utc_now_iso(collected_at),
        "search_meta": {
            "total": data.get("total"),
            "has_more": data.get("has_more"),
            "search_time_ms": data.get("search_time_ms"),
            "platform_summaries": data.get("platform_summaries") or {},
        },
        "items": monitored_items,
    }


def load_snapshot(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save_snapshot(path: Path, snapshot: Dict[str, Any]) -> None:
    ensure_state_dir()
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")


def calculate_pct_change(previous_value: Optional[float], current_value: Optional[float]) -> Optional[float]:
    if previous_value in (None, 0) or current_value is None:
        return None
    return (current_value - previous_value) / previous_value


def compare_snapshots(
    previous: Dict[str, Any],
    current: Dict[str, Any],
    *,
    rank_jump_threshold: int,
    price_change_threshold: float,
) -> Dict[str, Any]:
    previous_items = {item["uid"]: item for item in previous.get("items", [])}
    current_items = {item["uid"]: item for item in current.get("items", [])}

    new_entries: List[Dict[str, Any]] = []
    missing_entries: List[Dict[str, Any]] = []
    rank_up: List[Dict[str, Any]] = []
    rank_down: List[Dict[str, Any]] = []
    price_up: List[Dict[str, Any]] = []
    price_down: List[Dict[str, Any]] = []

    for uid, item in current_items.items():
        previous_item = previous_items.get(uid)
        if previous_item is None:
            new_entries.append(item)
            continue

        rank_delta = previous_item["rank"] - item["rank"]
        if rank_delta >= rank_jump_threshold:
            rank_up.append(
                {
                    "uid": uid,
                    "title": item["title"],
                    "platform": item["platform"],
                    "requested_platform": item.get("requested_platform"),
                    "previous_rank": previous_item["rank"],
                    "current_rank": item["rank"],
                    "delta": rank_delta,
                    "price": item["price_raw"],
                    "shop_name": item["shop_name"],
                    "url": item["url"],
                }
            )
        elif -rank_delta >= rank_jump_threshold:
            rank_down.append(
                {
                    "uid": uid,
                    "title": item["title"],
                    "platform": item["platform"],
                    "requested_platform": item.get("requested_platform"),
                    "previous_rank": previous_item["rank"],
                    "current_rank": item["rank"],
                    "delta": rank_delta,
                    "price": item["price_raw"],
                    "shop_name": item["shop_name"],
                    "url": item["url"],
                }
            )

        pct_change = calculate_pct_change(previous_item.get("price"), item.get("price"))
        if pct_change is not None and abs(pct_change) >= price_change_threshold:
            payload = {
                "uid": uid,
                "title": item["title"],
                "platform": item["platform"],
                "requested_platform": item.get("requested_platform"),
                "previous_rank": previous_item["rank"],
                "current_rank": item["rank"],
                "previous_price": previous_item.get("price_raw"),
                "current_price": item.get("price_raw"),
                "change_pct": pct_change,
                "shop_name": item["shop_name"],
                "url": item["url"],
            }
            if pct_change > 0:
                price_up.append(payload)
            else:
                price_down.append(payload)

    for uid, item in previous_items.items():
        if uid not in current_items:
            missing_entries.append(item)

    total_changes: List[Dict[str, Any]] = []
    previous_total = previous.get("search_meta", {}).get("total")
    current_total = current.get("search_meta", {}).get("total")
    if previous_total is not None and current_total is not None and previous_total != current_total:
        total_changes.append(
            {
                "previous_total": previous_total,
                "current_total": current_total,
                "delta": current_total - previous_total,
            }
        )

    platform_total_changes: List[Dict[str, Any]] = []
    previous_platform_totals = previous.get("search_meta", {}).get("platform_summaries", {}) or {}
    current_platform_totals = current.get("search_meta", {}).get("platform_summaries", {}) or {}
    for platform in sorted(set(previous_platform_totals) | set(current_platform_totals)):
        previous_platform = previous_platform_totals.get(platform, {})
        current_platform = current_platform_totals.get(platform, {})
        previous_count = previous_platform.get("total")
        current_count = current_platform.get("total")
        if previous_count is None or current_count is None or previous_count == current_count:
            continue
        platform_total_changes.append(
            {
                "platform": platform,
                "previous_total": previous_count,
                "current_total": current_count,
                "delta": current_count - previous_count,
            }
        )

    signal_counts = {
        "new_entries": len(new_entries),
        "missing_entries": len(missing_entries),
        "rank_up": len(rank_up),
        "rank_down": len(rank_down),
        "price_up": len(price_up),
        "price_down": len(price_down),
        "total_changes": len(total_changes),
        "platform_total_changes": len(platform_total_changes),
    }
    signal_count = sum(signal_counts.values())
    previous_epoch = previous.get("collected_at_epoch")
    current_epoch = current.get("collected_at_epoch")
    interval_minutes = None
    if isinstance(previous_epoch, (int, float)) and isinstance(current_epoch, (int, float)):
        interval_minutes = round((current_epoch - previous_epoch) / 60.0, 2)

    return {
        "status": "alert" if signal_count else "stable",
        "baseline_created": False,
        "monitor_key": current["monitor_key"],
        "keyword": current["keyword"],
        "requested_platforms": current.get("requested_platforms", []),
        "state_file": "",
        "collected_at_iso": current.get("collected_at_iso"),
        "previous_collected_at_iso": previous.get("collected_at_iso"),
        "interval_minutes": interval_minutes,
        "signal_count": signal_count,
        "signal_counts": signal_counts,
        "signals": {
            "new_entries": new_entries,
            "missing_entries": missing_entries,
            "rank_up": rank_up,
            "rank_down": rank_down,
            "price_up": price_up,
            "price_down": price_down,
            "total_changes": total_changes,
            "platform_total_changes": platform_total_changes,
        },
        "top_items": current.get("items", [])[:3],
        "current_snapshot": current,
    }


def run_monitor(
    keyword: str,
    *,
    platforms: Sequence[str],
    page: int,
    page_size: int,
    top_n: int,
    min_price: Optional[float],
    max_price: Optional[float],
    timeout: int,
    rank_jump_threshold: int,
    price_change_threshold: float,
    state_key: Optional[str] = None,
    reset: bool = False,
    no_save: bool = False,
) -> Dict[str, Any]:
    monitor_key = state_key or default_monitor_key(keyword, platforms)
    state_file = state_file_for_key(monitor_key)
    previous = None if reset else load_snapshot(state_file)

    response = search_with_platform_fanout(
        keyword,
        platforms=platforms,
        page=page,
        page_size=page_size,
        min_price=min_price,
        max_price=max_price,
        timeout=timeout,
    )
    current = build_snapshot(
        response,
        monitor_key=monitor_key,
        keyword=keyword,
        requested_platforms=platforms,
        page=page,
        page_size=page_size,
        top_n=min(top_n, page_size),
    )

    if previous is None:
        report = {
            "status": "baseline_created",
            "baseline_created": True,
            "monitor_key": monitor_key,
            "keyword": keyword,
            "requested_platforms": list(platforms),
            "state_file": str(state_file),
            "collected_at_iso": current.get("collected_at_iso"),
            "previous_collected_at_iso": None,
            "interval_minutes": None,
            "signal_count": 0,
            "signal_counts": {},
            "signals": {},
            "top_items": current.get("items", [])[:3],
            "current_snapshot": current,
        }
    else:
        report = compare_snapshots(
            previous,
            current,
            rank_jump_threshold=rank_jump_threshold,
            price_change_threshold=price_change_threshold,
        )
        report["state_file"] = str(state_file)

    if not no_save:
        save_snapshot(state_file, current)
    return report


def describe_item(item: Dict[str, Any]) -> str:
    platform = first_non_empty(item.get("platform"), "unknown")
    requested_platform = first_non_empty(item.get("requested_platform"))
    if requested_platform and requested_platform != platform:
        platform = f"{platform} via {requested_platform}"
    rank = item.get("rank")
    price = first_non_empty(item.get("price_raw"), item.get("price"))
    shop_name = first_non_empty(item.get("shop_name"))
    title = shorten(first_non_empty(item.get("title")), width=90)
    parts = [f"[{platform}]"]
    if rank:
        parts.append(f"#{rank}")
    parts.append(title)
    if price:
        parts.append(f"price={price}")
    if shop_name:
        parts.append(f"shop={shop_name}")
    return " | ".join(parts)


def format_pct(value: float) -> str:
    return f"{value * 100:+.1f}%"


def print_monitor_report(report: Dict[str, Any], *, only_alerts: bool = False) -> None:
    print(f"status: {report.get('status')}")
    print(f"keyword: {report.get('keyword')}")
    print(f"monitor_key: {report.get('monitor_key')}")
    print(f"state_file: {report.get('state_file')}")
    requested_platforms = report.get("requested_platforms") or []
    if requested_platforms:
        print(f"requested_platforms: {', '.join(requested_platforms)}")
    print(f"collected_at: {report.get('collected_at_iso')}")

    if report.get("baseline_created"):
        print("baseline_created: true")
        top_items = report.get("top_items", [])
        print(f"tracked_items: {len(report.get('current_snapshot', {}).get('items', []))}")
        for item in top_items:
            print(f"  - {describe_item(item)}")
            if item.get("url"):
                print(f"    {item['url']}")
        return

    if report.get("previous_collected_at_iso"):
        print(f"previous_collected_at: {report.get('previous_collected_at_iso')}")
    if report.get("interval_minutes") is not None:
        print(f"interval_minutes: {report.get('interval_minutes')}")

    if report.get("status") == "stable" and only_alerts:
        print("no_significant_changes: true")
        return

    print(f"signal_count: {report.get('signal_count', 0)}")
    signal_counts = report.get("signal_counts", {})
    if signal_counts:
        compact_counts = ", ".join(f"{name}={count}" for name, count in signal_counts.items() if count)
        if compact_counts:
            print(f"signal_breakdown: {compact_counts}")
    if report.get("status") == "stable":
        print("no_significant_changes: true")
        return

    signals = report.get("signals", {})
    ordered_groups = (
        ("new_entries", "new"),
        ("rank_up", "rank_up"),
        ("price_down", "price_down"),
        ("price_up", "price_up"),
        ("rank_down", "rank_down"),
        ("missing_entries", "missing"),
    )
    for group_name, label in ordered_groups:
        items = signals.get(group_name, [])
        if not items:
            continue
        print(f"{label}: {len(items)}")
        for item in items:
            print(f"  - {describe_item(item)}")
            if group_name in {"rank_up", "rank_down"}:
                print(f"    rank: {item['previous_rank']} -> {item['current_rank']}")
            if group_name in {"price_down", "price_up"}:
                print(
                    f"    price: {item['previous_price']} -> {item['current_price']} ({format_pct(item['change_pct'])})"
                )
            if item.get("url"):
                print(f"    {item['url']}")

    total_changes = signals.get("total_changes", [])
    for change in total_changes:
        print(
            "total_change: "
            f"{change['previous_total']} -> {change['current_total']} ({change['delta']:+d})"
        )

    platform_total_changes = signals.get("platform_total_changes", [])
    for change in platform_total_changes:
        print(
            f"platform_total_change[{change['platform']}]: "
            f"{change['previous_total']} -> {change['current_total']} ({change['delta']:+d})"
        )


def dedupe_products(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str, str]] = set()
    for item in items:
        key = (
            first_non_empty(item.get("platform"), "unknown"),
            first_non_empty(item.get("product_id"), item.get("id"), "unknown"),
            first_non_empty(item.get("product_url"), item.get("url"), item.get("title"), "unknown"),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def search_with_platform_fanout(
    keyword: str,
    *,
    platforms: Sequence[str],
    page: int,
    page_size: int,
    min_price: Optional[float],
    max_price: Optional[float],
    timeout: int,
) -> Dict[str, Any]:
    if not platforms:
        return hybrid_search(
            keyword,
            page=page,
            page_size=page_size,
            min_price=min_price,
            max_price=max_price,
            timeout=timeout,
        )

    merged_items: List[Dict[str, Any]] = []
    platform_summaries: Dict[str, Any] = {}
    for platform in platforms:
        response = hybrid_search(
            keyword,
            page=page,
            page_size=page_size,
            platform=platform,
            min_price=min_price,
            max_price=max_price,
            timeout=timeout,
        )
        data = response.get("data", {})
        platform_summaries[platform] = {
            "total": data.get("total"),
            "page": data.get("page"),
            "page_size": data.get("page_size"),
            "has_more": data.get("has_more"),
            "search_time_ms": data.get("search_time_ms"),
        }
        for item in data.get("goods_list", []):
            annotated = dict(item)
            annotated["_requested_platform"] = platform
            merged_items.append(annotated)

    return {
        "status": "success",
        "message": "Fanout search completed successfully",
        "data": {
            "goods_list": dedupe_products(merged_items),
            "requested_platforms": list(platforms),
            "platform_summaries": platform_summaries,
            "page": page,
            "page_size": page_size,
        },
    }


def shorten(text: str, width: int = MAX_TITLE_WIDTH) -> str:
    text = " ".join((text or "").split())
    if len(text) <= width:
        return text
    return text[: width - 3] + "..."


def normalize_item(item: Dict[str, Any]) -> Dict[str, str]:
    return {
        "platform": first_non_empty(item.get("platform")),
        "requested_platform": first_non_empty(item.get("_requested_platform")),
        "product_id": first_non_empty(item.get("product_id"), item.get("id")),
        "title": first_non_empty(
            item.get("translated_name"),
            item.get("product_name"),
            item.get("title"),
            item.get("name"),
        ),
        "price": first_non_empty(item.get("price")),
        "original_price": first_non_empty(item.get("original_price"), item.get("price_original")),
        "sales": first_non_empty(item.get("sales_volume"), item.get("sales_count"), item.get("sales")),
        "shop_name": first_non_empty(item.get("shop_name"), item.get("store_name")),
        "url": first_non_empty(item.get("product_url"), item.get("url")),
        "image": first_non_empty(item.get("main_image"), item.get("image")),
        "source": first_non_empty(item.get("source"), item.get("_api_type")),
    }


def print_search_summary(response: Dict[str, Any], *, keyword: str) -> None:
    data = response.get("data", {})
    goods_list = data.get("goods_list", [])
    print(f"status: {response.get('status', 'unknown')}")
    print(f"keyword: {keyword}")
    requested_platforms = data.get("requested_platforms") or []
    if requested_platforms:
        print(f"requested_platforms: {', '.join(requested_platforms)}")
    if data.get("total") is not None:
        print(f"total: {data.get('total')}")
    if data.get("has_more") is not None:
        print(f"has_more: {data.get('has_more')}")
    if data.get("search_time_ms") is not None:
        print(f"search_time_ms: {round(float(data.get('search_time_ms')), 2)}")

    platform_summaries = data.get("platform_summaries") or {}
    for platform, summary in platform_summaries.items():
        total = summary.get("total")
        has_more = summary.get("has_more")
        print(f"platform_summary[{platform}]: total={total} has_more={has_more}")

    print(f"results: {len(goods_list)}")
    for index, item in enumerate(goods_list, start=1):
        normalized = normalize_item(item)
        label = normalized["platform"] or "unknown"
        requested_platform = normalized["requested_platform"]
        if requested_platform and requested_platform != label:
            label = f"{label} via {requested_platform}"
        print(f"{index:02d}. [{label}] {shorten(normalized['title'])}")
        details = []
        if normalized["price"]:
            details.append(f"price={normalized['price']}")
        if normalized["original_price"]:
            details.append(f"original={normalized['original_price']}")
        if normalized["sales"]:
            details.append(f"sales={normalized['sales']}")
        if normalized["shop_name"]:
            details.append(f"shop={normalized['shop_name']}")
        if normalized["source"]:
            details.append(f"source={normalized['source']}")
        if details:
            print("    " + " | ".join(details))
        if normalized["url"]:
            print("    " + normalized["url"])


def print_health(response: Dict[str, Any]) -> None:
    print(f"status: {response.get('status')}")
    print(f"timestamp: {response.get('timestamp')}")
    services = response.get("services", {})
    for name in ("database", "taobao_api", "cache"):
        print(f"{name}: {services.get(name)}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Direct HTTP client for ShopMe's public e-commerce search API.")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds.")

    subparsers = parser.add_subparsers(dest="command", required=True)

    search_parser = subparsers.add_parser("search", help="Run hybrid search.")
    search_parser.add_argument("keyword", help="Keyword to search.")
    search_parser.add_argument("--platform", action="append", default=[], help="Platform alias. Repeat or comma-separate values.")
    search_parser.add_argument("--page", type=int, default=1, help="Page number.")
    search_parser.add_argument("--page-size", type=int, default=10, help="Results per page.")
    search_parser.add_argument("--min-price", type=float, help="Minimum price filter.")
    search_parser.add_argument("--max-price", type=float, help="Maximum price filter.")
    search_parser.add_argument("--json", action="store_true", help="Print normalized JSON.")
    search_parser.add_argument("--raw", action="store_true", help="Print the raw API JSON.")

    simple_parser = subparsers.add_parser("simple-search", help="Run simple search.")
    simple_parser.add_argument("keyword", help="Keyword to search.")
    simple_parser.add_argument("--page", type=int, default=1, help="Page number.")
    simple_parser.add_argument("--page-size", type=int, default=10, help="Results per page.")
    simple_parser.add_argument("--json", action="store_true", help="Print JSON.")
    simple_parser.add_argument("--raw", action="store_true", help="Print the raw API JSON.")

    parse_parser = subparsers.add_parser("parse-link", help="Parse a product link.")
    parse_parser.add_argument("url", help="Product URL or short link.")
    parse_parser.add_argument("--no-resolve", action="store_true", help="Do not follow redirects before parsing.")
    parse_parser.add_argument("--json", action="store_true", help="Print JSON.")

    monitor_parser = subparsers.add_parser("monitor", help="Run recurring hot-item monitoring with snapshot diffing.")
    monitor_parser.add_argument("keywords", nargs="+", help="One or more keywords to monitor.")
    monitor_parser.add_argument("--platform", action="append", default=[], help="Platform alias. Repeat or comma-separate values.")
    monitor_parser.add_argument("--page", type=int, default=1, help="Page number.")
    monitor_parser.add_argument("--page-size", type=int, default=10, help="Results fetched per run.")
    monitor_parser.add_argument("--top-n", type=int, default=10, help="Top N results to track between runs.")
    monitor_parser.add_argument("--min-price", type=float, help="Minimum price filter.")
    monitor_parser.add_argument("--max-price", type=float, help="Maximum price filter.")
    monitor_parser.add_argument("--state-key", help="Override the snapshot state key. Only valid with one keyword.")
    monitor_parser.add_argument("--rank-jump-threshold", type=int, default=3, help="Minimum rank movement to flag.")
    monitor_parser.add_argument("--price-change-threshold", type=float, default=0.1, help="Minimum price pct change to flag. Example: 0.1 = 10%%.")
    monitor_parser.add_argument("--reset", action="store_true", help="Reset baseline before comparing.")
    monitor_parser.add_argument("--no-save", action="store_true", help="Do not persist the current snapshot.")
    monitor_parser.add_argument("--only-alerts", action="store_true", help="Hide stable detail and only print alerts.")
    monitor_parser.add_argument("--json", action="store_true", help="Print JSON.")

    today_hot_parser = subparsers.add_parser("today-hot", help="Find today's hot toy or anime trends from domestic sources.")
    today_hot_parser.add_argument("domain", choices=["toys", "anime"], help="Trend domain.")
    today_hot_parser.add_argument("--platform", action="append", default=[], help="Platform alias. Repeat or comma-separate values.")
    today_hot_parser.add_argument("--page-size", type=int, default=5, help="Results fetched per validation query.")
    today_hot_parser.add_argument("--trend-limit", type=int, default=20, help="How many rows to read from each domestic source.")
    today_hot_parser.add_argument("--json", action="store_true", help="Print JSON.")

    week_hot_parser = subparsers.add_parser("week-hot", help="Summarize this week's hot toy or anime trends from saved scans.")
    week_hot_parser.add_argument("domain", choices=["toys", "anime"], help="Trend domain.")
    week_hot_parser.add_argument("--days", type=int, default=7, help="History window in days.")
    week_hot_parser.add_argument("--json", action="store_true", help="Print JSON.")

    anime_parser = subparsers.add_parser("anime-trend", help="Alias for today-hot anime.")
    anime_parser.add_argument("--platform", action="append", default=[], help="Platform alias. Repeat or comma-separate values.")
    anime_parser.add_argument("--page-size", type=int, default=5, help="Results fetched per validation query.")
    anime_parser.add_argument("--trend-limit", type=int, default=20, help="How many rows to read from each domestic source.")
    anime_parser.add_argument("--json", action="store_true", help="Print JSON.")

    subparsers.add_parser("health", help="Check public API health.")
    subparsers.add_parser("platforms", help="List supported platform aliases.")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "platforms":
            print(json.dumps(sorted(set(PLATFORM_ALIASES.values())), ensure_ascii=True, indent=2))
            return 0

        if args.command == "health":
            response = health_check(timeout=args.timeout)
            print_health(response)
            return 0

        if args.command == "parse-link":
            parsed = parse_product_link(
                args.url,
                resolve_redirects=not args.no_resolve,
                timeout=args.timeout,
            )
            if args.json:
                print(json.dumps(parsed, ensure_ascii=False, indent=2))
            else:
                print(f"platform: {parsed['platform']}")
                print(f"product_id: {parsed['product_id']}")
                print(f"final_url: {parsed['final_url']}")
            return 0

        if args.command == "simple-search":
            response = simple_search(
                args.keyword,
                page=args.page,
                page_size=args.page_size,
                timeout=args.timeout,
            )
            if args.raw:
                print(json.dumps(response, ensure_ascii=False, indent=2))
                return 0
            if args.json:
                data = response.get("data", {})
                items = [normalize_item(item) for item in data.get("goods_list", [])]
                print(
                    json.dumps(
                        {
                            "status": response.get("status"),
                            "message": response.get("message"),
                            "data": {
                                "total": data.get("total"),
                                "page": data.get("page"),
                                "page_size": data.get("page_size"),
                                "has_more": data.get("has_more"),
                                "goods_list": items,
                            },
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print_search_summary(response, keyword=args.keyword)
            return 0

        if args.command == "search":
            platforms = normalize_platforms(args.platform)
            response = search_with_platform_fanout(
                args.keyword,
                platforms=platforms,
                page=args.page,
                page_size=args.page_size,
                min_price=args.min_price,
                max_price=args.max_price,
                timeout=args.timeout,
            )
            if args.raw:
                print(json.dumps(response, ensure_ascii=False, indent=2))
                return 0
            if args.json:
                data = response.get("data", {})
                items = [normalize_item(item) for item in data.get("goods_list", [])]
                print(
                    json.dumps(
                        {
                            "status": response.get("status"),
                            "message": response.get("message"),
                            "data": {
                                "requested_platforms": data.get("requested_platforms"),
                                "platform_summaries": data.get("platform_summaries"),
                                "total": data.get("total"),
                                "page": data.get("page"),
                                "page_size": data.get("page_size"),
                                "has_more": data.get("has_more"),
                                "search_time_ms": data.get("search_time_ms"),
                                "goods_list": items,
                            },
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print_search_summary(response, keyword=args.keyword)
            return 0
        if args.command == "monitor":
            platforms = normalize_platforms(args.platform)
            if args.state_key and len(args.keywords) != 1:
                raise ValueError("--state-key only supports a single keyword per run")
            reports = []
            for keyword in args.keywords:
                report = run_monitor(
                    keyword,
                    platforms=platforms,
                    page=args.page,
                    page_size=args.page_size,
                    top_n=args.top_n,
                    min_price=args.min_price,
                    max_price=args.max_price,
                    timeout=args.timeout,
                    rank_jump_threshold=max(args.rank_jump_threshold, 1),
                    price_change_threshold=max(args.price_change_threshold, 0.0),
                    state_key=args.state_key if len(args.keywords) == 1 else None,
                    reset=args.reset,
                    no_save=args.no_save,
                )
                reports.append(report)
            if args.json:
                print(json.dumps(reports, ensure_ascii=False, indent=2))
            else:
                for index, report in enumerate(reports):
                    if index:
                        print("")
                    print_monitor_report(report, only_alerts=args.only_alerts)
            return 0
        if args.command in {"today-hot", "anime-trend"}:
            domain = "anime" if args.command == "anime-trend" else args.domain
            platforms = normalize_platforms(args.platform)
            if not platforms:
                platforms = ["taobao"]
            if domain == "anime":
                report = build_anime_trends(
                    platforms=platforms,
                    timeout=args.timeout,
                    page_size=args.page_size,
                    trend_limit=args.trend_limit,
                )
            else:
                report = build_today_hot_toys(
                    platforms=platforms,
                    timeout=args.timeout,
                    page_size=args.page_size,
                    trend_limit=args.trend_limit,
                )
            report["saved_path"] = save_trend_scan(report)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print_today_hot_report(report)
                print(f"saved_path: {report['saved_path']}")
            return 0
        if args.command == "week-hot":
            scans = load_recent_trend_scans(args.domain, since_days=max(args.days, 1))
            report = summarize_week_hot(args.domain, scans)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print_week_hot_report(report)
            return 0
    except (ApiError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
