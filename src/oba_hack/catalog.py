"""상품 조회와 선택. 실제 쇼핑몰 대신 모의 카탈로그를 쓴다 (과제 조건: 결제는 테스트)."""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from urllib.parse import quote
from functools import lru_cache
from pathlib import Path


@lru_cache
def _data() -> dict:
    return json.loads((Path(__file__).parent / "catalog.json").read_text())


def products() -> list[dict]:
    return _data()["products"]


def product(pid: str) -> dict | None:
    return next((p for p in products() if p["id"] == pid), None)


def history(caller: str) -> list[dict]:
    """데모용 기본 구매 이력 (catalog.json). 계정별 이력은 pipeline.purchase_history가 여기에 실제 결제를 더한다."""
    return [h for h in _data()["purchase_history"] if h["caller"] == caller]


def all_keywords() -> list[tuple[str, dict]]:
    """(키워드, 상품) 목록, 긴 키워드 우선 (‘주방세제’가 ‘세제’보다 먼저 잡히도록)."""
    pairs = [(k, p) for p in products() for k in p["keywords"]]
    return sorted(pairs, key=lambda kp: -len(kp[0]))


def search(item: str, detail: str = "", bought_history: list[dict] | None = None) -> list[dict]:
    """요청 품목에 맞는 후보를 점수순으로 돌려준다. 각 후보에 선택 근거(reasons)를 붙인다.

    bought_history: 그 부모님의 구매 이력 [{product_id, date}] — 지난번에 받으신 상품을 우선한다.
    """
    bought: dict[str, str] = {}
    for h in bought_history or []:  # 같은 상품을 여러 번 샀으면 가장 최근 날짜
        bought[h["product_id"]] = max(bought.get(h["product_id"], ""), h.get("date", ""))
    numbers = set(re.findall(r"\d+", detail or ""))
    out = []
    for p in products():
        # 품목명과 맞는 키워드가 설명 문구(예: '무릎 관절에 좋은')보다 훨씬 중요하다
        item_hits = [k for k in p["keywords"] if item and (k in item or item in k or _sounds_like(k, item))]
        detail_hits = [k for k in p["keywords"] if detail and k in detail and k not in item_hits]
        if not item_hits and not detail_hits and not (item and item in p["name"]):
            continue
        score = 25 * len(item_hits) + 4 * len(detail_hits) + (10 if item and item in p["name"] else 0)
        reasons = []
        if p["id"] in bought:
            score += 8
            reasons.append(f"지난번({bought[p['id']]})에 받으신 상품")
        if numbers and any(n in re.findall(r"\d+", p["name"]) for n in numbers):
            score += 6
            reasons.append(f"말씀하신 규격({detail})과 일치")
        score += p["rating"]
        reasons.append(f"평점 {p['rating']} · {p['delivery']}")
        out.append({**p, "score": round(score, 2), "reasons": reasons})
    out.sort(key=lambda c: (-c["score"], c["price"]))
    if len(out) > 1 and len(out[0]["reasons"]) == 1:  # 이력·규격 근거가 없으면 '알아서 골라 달라'는 부탁에 맞춘 이유
        out[0]["reasons"].insert(0, "같은 품목 중 평점이 가장 높아요")
    return out


def _sounds_like(keyword: str, item: str) -> bool:
    """통화 받아쓰기 오타("콘도로 이친", "콘도르이친")도 같은 품목으로 본다. 짧은 단어는 오인이 잦아 제외."""
    a, b = keyword.replace(" ", ""), item.replace(" ", "")
    return len(a) >= 4 and len(b) >= 4 and (a == b or SequenceMatcher(None, a, b).ratio() >= 0.8)


# ---------- 카탈로그에 없는 물건: vooy 커넥터에 맡겨 실제 쇼핑몰에서 산다 (docs/VOOY_HANDOFF.md §2) ----------

# 다나와는 가격 비교만 하므로 구매는 최저가 판매처에서 한다.
PURCHASE_CONNECTORS: dict[str, dict] = {
    "kurly": {"connector": "market-kurly", "service": "마켓컬리", "fallback": ["daiso"],
              "action": "search-products로 찾아 주문"},
    "danawa": {"connector": "danawa", "service": "다나와", "fallback": ["ohouse"],
               "action": "가격 비교로 최저가 판매처를 찾아 그 쇼핑몰(주로 네이버 스마트스토어)에서 주문"},
    "danawa_health": {"connector": "danawa", "service": "다나와", "fallback": [],
                      "action": "가격 비교로 최저가 판매처를 찾아 그 쇼핑몰(주로 네이버 스마트스토어)에서 주문"},
}
CATEGORY_CONNECTOR = {"식품": "kurly", "생활용품": "kurly", "의약외품": "kurly", "가전": "danawa", "건강식품": "danawa_health"}
_GUESS = [
    ("건강식품", re.compile(r"영양제|비타민|오메가|유산균|홍삼|관절|글루코사민|이친|루테인|칼슘|마그네슘|프로폴리스|약")),
    ("가전", re.compile(r"전기|청소기|밥솥|드라이기|선풍기|히터|가습기|제습기|냉장고|세탁기|티비|TV|리모컨|안마|전자레인지|에어프라이어|매트")),
    ("식품", re.compile(r"쌀|계란|우유|과일|사과|배|귤|고기|생선|라면|반찬|두부|떡|빵|커피|생수|간장|된장|고추장|참기름|김치")),
]


def guess_category(text: str) -> str:
    return next((c for c, pat in _GUESS if pat.search(text or "")), "생활용품")


def purchase_connector(product: dict) -> dict:
    return PURCHASE_CONNECTORS[CATEGORY_CONNECTOR.get(product.get("category", ""), "kurly")]


def open_product(item: str, detail: str, cap: int) -> dict:
    """카탈로그에 없는 물건. 가격은 모르니 price에 최대 금액(cap)을 넣고, 실제 상품은 vooy가 쇼핑몰에서 고른다."""
    category = guess_category(f"{item} {detail}")
    service = purchase_connector({"category": category})["service"]
    return {"id": f"open:{item}", "name": f"{item} {detail}".strip(), "category": category, "price": cap,
            "keywords": [item], "rating": 0, "delivery": "쇼핑몰마다 다름", "open": True,
            "reasons": [f"우리 상품 목록에 없어 Vooy가 {service}에서 찾아 사요"]}


def merchant_of(url: str) -> str:
    if "11st.co.kr" in url:
        return "11번가"
    if "naver.com" in url:
        return "네이버 스마트스토어"
    return "쇼핑몰"


def buy_link(product: dict, keyword: str = "") -> tuple[str, str, str]:
    """(링크, 종류, 쇼핑몰). 주문에 지정된 상품 링크(11번가·네이버)가 있으면 그것, 없으면 네이버쇼핑 검색 링크."""
    url = product.get("buy_url") or product.get("naver_url")
    if url:
        return url, "product", merchant_of(url)
    link, kind = naver_link(product, keyword)
    return link, kind, "네이버쇼핑"


def naver_link(product: dict, keyword: str = "") -> tuple[str, str]:
    """(링크, 종류). 상품에 지정된 네이버 상품 링크가 있으면 그것, 없으면 네이버쇼핑 검색 링크."""
    if product.get("naver_url"):
        return product["naver_url"], "product"
    q = (keyword or (product.get("keywords") or [""])[0] or product.get("name", "")).strip()
    return f"https://search.shopping.naver.com/search/all?query={quote(q)}", "search"
