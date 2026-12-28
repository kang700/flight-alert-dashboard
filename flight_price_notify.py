import html as html_lib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import requests

KST = timezone(timedelta(hours=9))

WATCH_LIST_PATH = Path("watch_list.json")
DOCS_DIR = Path("docs")
PRICE_RESULTS_PATH = DOCS_DIR / "price_results.json"
PRICE_DASHBOARD_PATH = DOCS_DIR / "index.html"
PRICE_DASHBOARD_ALT_PATH = DOCS_DIR / "price_dashboard.html"

# GitHub Pages 공개 저장소 사용 시 저장소 이름을 환경변수(GITHUB_REPOSITORY)에서 자동 감지
DEFAULT_REPO_FULL = os.environ.get("GITHUB_REPOSITORY", "kang700/flight-alert-dashboard")
if "/" in DEFAULT_REPO_FULL:
    GITHUB_OWNER, GITHUB_REPO = DEFAULT_REPO_FULL.split("/", 1)
else:
    GITHUB_OWNER, GITHUB_REPO = "kang700", "flight-alert-dashboard"
GITHUB_BRANCH = os.environ.get("GITHUB_REF_NAME", "main")

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"


def send_telegram(message: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[건너뜀] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 환경변수가 비어 있습니다.")
        return
    try:
        safe_msg = message if len(message) <= 3900 else message[:3880] + "\n...(이하 생략)"
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": safe_msg,
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        if not resp.ok:
            print(f"[경고] 텔레그램 발송 실패 ({resp.status_code}): {resp.text[:200]}")
            return
        print("[완료] 텔레그램 발송 성공")
    except Exception as e:
        # 텔레그램 발송 오류가 나더라도 대시보드(GitHub Pages) 배포는 중단되지 않도록 처리
        print(f"[경고] 텔레그램 발송 예외(대시보드 배포는 계속 진행): {e}")


def load_watch_list() -> List[Dict[str, Any]]:
    if not WATCH_LIST_PATH.exists():
        return []
    try:
        data = json.loads(WATCH_LIST_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception as e:
        print(f"[오류] watch_list.json 파싱 실패: {e}")
        return []


def build_google_flights_url(item: Dict[str, Any]) -> str:
    origin = item["origin"]
    dest = item["destination"]
    dep = item["outbound_date"]
    ret = str(item.get("return_date", "")).strip()
    if ret:
        q = f"Flights to {dest} from {origin} on {dep} through {ret}"
    else:
        q = f"Flights to {dest} from {origin} on {dep} one way"
    return f"https://www.google.com/travel/flights?q={requests.utils.quote(q)}&curr=KRW&hl=ko"


def build_naver_flights_url(item: Dict[str, Any]) -> str:
    origin = item["origin"]
    dest = item["destination"]
    dep = item["outbound_date"].replace("-", "")
    ret = str(item.get("return_date", "")).strip().replace("-", "")
    adults = int(item.get("adults", 1))
    if ret:
        return f"https://flight.naver.com/flights/international/{origin}-{dest}-{dep}/{dest}-{origin}-{ret}?adult={adults}&fareType=Y"
    return f"https://flight.naver.com/flights/international/{origin}-{dest}-{dep}?adult={adults}&fareType=Y"


def fetch_cheapest_flight(item: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    dep = item["outbound_date"]
    ret = str(item.get("return_date", "")).strip()
    if ret and ret < dep:
        raise ValueError(f"귀국일({ret})이 출발일({dep})보다 빠릅니다.")

    params: Dict[str, Any] = {
        "engine": "google_flights",
        "departure_id": item["origin"],
        "arrival_id": item["destination"],
        "outbound_date": dep,
        "currency": "KRW",
        "hl": "ko",
        "gl": "kr",
        "adults": int(item.get("adults", 1)),
        "type": "1" if ret else "2",
        "api_key": api_key,
    }
    if ret:
        params["return_date"] = ret

    resp = requests.get(SERPAPI_ENDPOINT, params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    if "error" in data:
        raise RuntimeError(data["error"])

    offers = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    priced = [o for o in offers if isinstance(o.get("price"), (int, float))]
    if not priced:
        return {}

    priced.sort(key=lambda x: x["price"])
    best = priced[0]

    legs = best.get("flights") or []
    airlines = sorted({leg.get("airline", "") for leg in legs if leg.get("airline")})
    airline_str = ", ".join(airlines) if airlines else "항공사 정보 없음"
    stops = max(len(legs) - 1, 0)
    stops_str = "직항" if stops == 0 else f"경유 {stops}회"

    total_min = best.get("total_duration")
    dur_str = f"{total_min // 60}시간 {total_min % 60}분" if isinstance(total_min, int) else "-"

    search_url = (data.get("search_metadata") or {}).get("google_flights_url") or build_google_flights_url(item)

    return {
        "price": int(best["price"]),
        "airline": airline_str,
        "stops": stops_str,
        "duration": dur_str,
        "google_url": search_url,
        "naver_url": build_naver_flights_url(item),
    }


def build_dashboard_html(
    watch_list: List[Dict[str, Any]],
    results: List[Dict[str, Any]],
    updated_at: str,
) -> str:
    watch_json = json.dumps(watch_list, ensure_ascii=False).replace("</", "<\\/")
    results_json = json.dumps(results, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
  <title>항공권 자동 감시 대시보드</title>
  <style>
    :root {{
      --bg: #f4f6f9;
      --surface: #ffffff;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #64748b;
      --accent: #2563eb;
      --accent-soft: #eff6ff;
      --green: #059669;
      --green-soft: #ecfdf5;
      --red: #dc2626;
      --red-soft: #fef2f2;
      --amber: #d97706;
      --amber-soft: #fffbeb;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 16px 12px 60px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif;
      line-height: 1.45;
    }}
    .wrap {{ max-width: 960px; margin: 0 auto; }}
    .header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 14px;
    }}
    h1 {{ margin: 0; font-size: 20px; font-weight: 800; letter-spacing: -0.02em; }}
    h2 {{ margin: 0 0 12px; font-size: 16px; font-weight: 800; }}
    .sub {{ margin: 3px 0 0; font-size: 12px; color: var(--muted); }}
    .panel {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px;
      margin-bottom: 14px;
    }}
    .conn-bar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 10px 14px;
      border-radius: 12px;
      background: var(--accent-soft);
      border: 1px solid #bfdbfe;
      font-size: 13px;
      margin-bottom: 14px;
    }}
    .conn-bar.connected {{
      background: var(--green-soft);
      border-color: #a7f3d0;
      color: #065f46;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
      gap: 12px;
    }}
    .card {{
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px;
      background: #fff;
    }}
    .card.hit {{ border-color: #6ee7b7; background: #f0fdf4; }}
    .card-top {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 4px;
    }}
    .badge {{
      font-size: 11px;
      font-weight: 700;
      padding: 3px 8px;
      border-radius: 999px;
      white-space: nowrap;
    }}
    .badge-hit {{ background: var(--green-soft); color: var(--green); }}
    .badge-wait {{ background: var(--accent-soft); color: var(--accent); }}
    .badge-err {{ background: var(--red-soft); color: var(--red); }}
    .badge-off {{ background: #f1f5f9; color: var(--muted); }}
    .price-val {{ font-size: 20px; font-weight: 800; margin: 4px 0; }}
    .meta {{ font-size: 12px; color: var(--muted); margin-bottom: 6px; }}
    .links {{ display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }}
    .btn-link {{
      display: inline-block;
      text-decoration: none;
      font-size: 12px;
      font-weight: 700;
      padding: 6px 10px;
      border-radius: 8px;
      border: 1px solid var(--border);
      color: var(--text);
      background: #f8fafc;
    }}
    .form-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
      gap: 10px;
    }}
    label {{ display: block; font-size: 12px; font-weight: 700; color: #334155; margin-bottom: 4px; }}
    input, select {{
      width: 100%;
      padding: 9px 10px;
      border: 1px solid var(--border);
      border-radius: 9px;
      font-size: 14px;
      background: #fff;
    }}
    input:focus, select:focus {{ outline: none; border-color: var(--accent); }}
    .row-actions {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 12px; }}
    button {{
      border: none;
      border-radius: 9px;
      padding: 9px 14px;
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
    }}
    button:disabled {{ opacity: 0.6; cursor: not-allowed; }}
    .btn-primary {{ background: var(--accent); color: #fff; }}
    .btn-green {{ background: var(--green); color: #fff; }}
    .btn-soft {{ background: #f1f5f9; color: #334155; border: 1px solid var(--border); }}
    .btn-danger {{ background: var(--red-soft); color: var(--red); }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 9px 6px; border-bottom: 1px solid var(--border); vertical-align: middle; }}
    th {{ font-size: 12px; color: var(--muted); font-weight: 700; }}
    .table-wrap {{ overflow-x: auto; margin-top: 14px; }}
    .toast {{
      display: none;
      margin-top: 10px;
      padding: 10px 12px;
      border-radius: 9px;
      font-size: 13px;
      font-weight: 600;
      background: var(--green-soft);
      color: var(--green);
    }}
    .toast.err {{ background: var(--red-soft); color: var(--red); }}
    .toast.info {{ background: var(--amber-soft); color: var(--amber); }}
    .hint {{ font-size: 12px; color: var(--muted); margin-top: 6px; }}
    .modal-box {{
      display: none;
      margin-top: 10px;
      padding: 12px;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: #f8fafc;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="header">
      <div>
        <h1>✈️ 항공권 자동 감시 대시보드</h1>
        <p class="sub">최근 조회: {html_lib.escape(updated_at)} (KST) · 매일 오전 9시 자동 조회 &amp; 조건 변경 시 즉시 재조회</p>
      </div>
      <button type="button" class="btn-soft" id="refreshBtn">🔄 새로고침</button>
    </div>

    <div class="conn-bar" id="connBar">
      <span id="connStatus">🔗 처음 1회만 자동 저장 키를 연결하면, 이후 휴대폰/PC에서 추가·수정 시 알아서 반영됩니다.</span>
      <button type="button" class="btn-primary" id="toggleConnBtn">자동 저장 연결</button>
    </div>
    <div class="modal-box" id="connBox">
      <p class="hint" style="margin-top:0;">
        GitHub Fine-grained token(저장소: <b>{GITHUB_OWNER}/{GITHUB_REPO}</b>, 권한: <b>Contents Read &amp; Write</b>)을 입력하면
        이 기기의 브라우저에만 안전하게 저장됩니다.
      </p>
      <div class="row-actions" style="margin-top:8px;">
        <input id="ghTokenInput" type="password" placeholder="github_pat_..." style="max-width:340px;">
        <button type="button" class="btn-green" id="saveTokenBtn">연결 저장</button>
        <button type="button" class="btn-soft" id="clearTokenBtn">연결 해제</button>
      </div>
    </div>

    <div class="panel">
      <h2>📊 현재 최저가 현황</h2>
      <div class="grid" id="resultGrid"></div>
    </div>

    <div class="panel">
      <h2>➕ 감시 노선 추가 / 수정 (자동 반영)</h2>
      <datalist id="airportCodes">
        <!-- 한국 -->
        <option value="ICN">인천 (ICN)</option>
        <option value="GMP">김포 (GMP)</option>
        <option value="CJU">제주 (CJU)</option>
        <option value="PUS">김해/부산 (PUS)</option>
        <!-- 중국 주요 공항 -->
        <option value="PEK">베이징 서우두 (PEK)</option>
        <option value="PKX">베이징 다싱 (PKX)</option>
        <option value="PVG">상하이 푸동 (PVG)</option>
        <option value="SHA">상하이 홍차오 (SHA)</option>
        <option value="TAO">칭다오 (TAO)</option>
        <option value="CAN">광저우 (CAN)</option>
        <option value="SZX">선전 (SZX)</option>
        <option value="CTU">청두 (CTU)</option>
        <option value="XIY">시안 (XIY)</option>
        <option value="CKG">충칭 (CKG)</option>
        <option value="HGH">항저우 (HGH)</option>
        <option value="DLC">다롄 (DLC)</option>
        <option value="SHE">선양 (SHE)</option>
        <option value="YNT">옌타이 (YNT)</option>
        <option value="WEH">웨이하이 (WEH)</option>
        <option value="XMN">샤멘 (XMN)</option>
        <option value="CSX">창사 (CSX)</option>
        <option value="WUH">우한 (WUH)</option>
        <option value="KMG">쿤밍 (KMG)</option>
        <option value="SYX">싼야 (SYX)</option>
        <option value="HAK">하이커우 (HAK)</option>
        <option value="HRB">하얼빈 (HRB)</option>
        <option value="MFM">마카오 (MFM)</option>
        <!-- 동남아 / 중화권 / 일본 / 대양주 -->
        <option value="BKK">방콕 수완나품 (BKK)</option>
        <option value="DMK">방콕 돈므앙 (DMK)</option>
        <option value="HKT">푸켓 (HKT)</option>
        <option value="CNX">치앙마이 (CNX)</option>
        <option value="KIX">오사카 간사이 (KIX)</option>
        <option value="NRT">도쿄 나리타 (NRT)</option>
        <option value="HND">도쿄 하네다 (HND)</option>
        <option value="FUK">후쿠오카 (FUK)</option>
        <option value="CTS">삿포로 (CTS)</option>
        <option value="OKA">오키나와 (OKA)</option>
        <option value="DAD">다낭 (DAD)</option>
        <option value="CXR">나트랑 (CXR)</option>
        <option value="PQC">푸꾸옥 (PQC)</option>
        <option value="TPE">타이베이 (TPE)</option>
        <option value="HKG">홍콩 (HKG)</option>
        <option value="SIN">싱가포르 (SIN)</option>
        <option value="GUM">괌 (GUM)</option>
      </datalist>

      <form id="routeForm">
        <input type="hidden" id="editIndex" value="-1">
        <div class="form-grid">
          <div>
            <label>출발 공항</label>
            <input id="fOrigin" type="text" list="airportCodes" value="ICN" maxlength="3" required>
          </div>
          <div>
            <label>도착 공항</label>
            <input id="fDest" type="text" list="airportCodes" placeholder="예: PVG, TAO, CXR" maxlength="3" required>
          </div>
          <div>
            <label>노선 이름 (선택)</label>
            <input id="fLabel" type="text" placeholder="비우면 자동 생성">
          </div>
          <div>
            <label>출발일</label>
            <input id="fOutDate" type="date" required>
          </div>
          <div>
            <label>여행 기간 (자동 계산)</label>
            <select id="fDuration">
              <option value="">직접 선택</option>
              <option value="2">2박 3일</option>
              <option value="3">3박 4일</option>
              <option value="4" selected>4박 5일</option>
              <option value="5">5박 6일</option>
              <option value="6">6박 7일</option>
              <option value="7">7박 8일</option>
              <option value="0">편도</option>
            </select>
          </div>
          <div>
            <label>귀국일</label>
            <input id="fRetDate" type="date">
          </div>
          <div>
            <label>최소 가격 (원, 선택)</label>
            <input id="fMinPrice" type="number" step="10000" min="0" value="0">
          </div>
          <div>
            <label>최대 목표가 (원)</label>
            <input id="fTarget" type="number" step="10000" min="10000" placeholder="300000" required>
          </div>
          <div>
            <label>성인 인원</label>
            <input id="fAdults" type="number" min="1" max="9" value="1" required>
          </div>
        </div>
        <div class="row-actions">
          <button type="submit" class="btn-primary" id="submitBtn">추가하고 즉시 반영</button>
          <button type="button" class="btn-soft" id="cancelEditBtn" style="display:none;">수정 취소</button>
        </div>
      </form>
      <div class="toast" id="toast"></div>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>상태</th>
              <th>노선</th>
              <th>일정</th>
              <th>가격 범위</th>
              <th>인원</th>
              <th>관리</th>
            </tr>
          </thead>
          <tbody id="watchTableBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <script>
    const GITHUB_OWNER = "{GITHUB_OWNER}";
    const GITHUB_REPO = "{GITHUB_REPO}";
    const GITHUB_BRANCH = "{GITHUB_BRANCH}";
    let watchList = {watch_json};
    let results = {results_json};
    let isSaving = false;

    const resultGrid = document.getElementById('resultGrid');
    const watchTableBody = document.getElementById('watchTableBody');
    const toast = document.getElementById('toast');
    const form = document.getElementById('routeForm');
    const editIndexEl = document.getElementById('editIndex');
    const submitBtn = document.getElementById('submitBtn');
    const cancelEditBtn = document.getElementById('cancelEditBtn');
    const connBar = document.getElementById('connBar');
    const connStatus = document.getElementById('connStatus');
    const connBox = document.getElementById('connBox');
    const ghTokenInput = document.getElementById('ghTokenInput');
    const fOutDate = document.getElementById('fOutDate');
    const fRetDate = document.getElementById('fRetDate');
    const fDuration = document.getElementById('fDuration');

    const CITY_NAMES = {{
      ICN: '인천', GMP: '김포', CJU: '제주', PUS: '부산',
      PEK: '베이징(서우두)', PKX: '베이징(다싱)', PVG: '상하이(푸동)', SHA: '상하이(홍차오)',
      TAO: '칭다오', CAN: '광저우', SZX: '선전', CTU: '청두', XIY: '시안', CKG: '충칭',
      HGH: '항저우', DLC: '다롄', SHE: '선양', YNT: '옌타이', WEH: '웨이하이',
      XMN: '샤멘', CSX: '창사', WUH: '우한', KMG: '쿤밍', SYX: '싼야', HAK: '하이커우',
      HRB: '하얼빈', MFM: '마카오',
      BKK: '방콕', DMK: '방콕(돈므앙)', HKT: '푸켓', CNX: '치앙마이',
      KIX: '오사카', NRT: '도쿄(나리타)', HND: '도쿄(하네다)', FUK: '후쿠오카',
      CTS: '삿포로', OKA: '오키나와', DAD: '다낭', CXR: '나트랑',
      PQC: '푸꾸옥', TPE: '타이베이', HKG: '홍콩', SIN: '싱가포르', GUM: '괌'
    }};

    function getToken() {{ return (localStorage.getItem('flight_gh_token') || '').trim(); }}

    function updateConnUI() {{
      const hasToken = !!getToken();
      if (hasToken) {{
        connBar.classList.add('connected');
        connStatus.textContent = '✅ 자동 저장 연결됨 — 노선 추가·수정·삭제 시 즉시 반영 & 재조회됩니다.';
        document.getElementById('toggleConnBtn').textContent = '연결 설정';
      }} else {{
        connBar.classList.remove('connected');
        connStatus.textContent = '🔗 처음 1회만 자동 저장 키를 연결하면, 이후 휴대폰/PC에서 추가·수정 시 알아서 반영됩니다.';
        document.getElementById('toggleConnBtn').textContent = '자동 저장 연결';
      }}
    }}

    function showToast(msg, type = 'ok') {{
      toast.textContent = msg;
      toast.className = type === 'err' ? 'toast err' : (type === 'info' ? 'toast info' : 'toast');
      toast.style.display = 'block';
      clearTimeout(showToast._t);
      showToast._t = setTimeout(() => toast.style.display = 'none', 5500);
    }}

    function fmtKrw(n) {{
      return Number(n || 0).toLocaleString('ko-KR') + '원';
    }}

    function fmtRange(minP, maxP) {{
      const lo = Number(minP || 0);
      const hi = Number(maxP || 0);
      return lo > 0 ? `${{fmtKrw(lo)}} ~ ${{fmtKrw(hi)}}` : `~ ${{fmtKrw(hi)}} 이하`;
    }}

    function calcReturnDate() {{
      const dep = fOutDate.value;
      const dur = fDuration.value;
      if (!dep || dur === '') return;
      if (dur === '0') {{
        fRetDate.value = '';
        return;
      }}
      const d = new Date(dep + 'T00:00:00');
      d.setDate(d.getDate() + Number(dur));
      const y = d.getFullYear();
      const m = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      fRetDate.value = `${{y}}-${{m}}-${{day}}`;
    }}

    fOutDate.addEventListener('change', calcReturnDate);
    fDuration.addEventListener('change', calcReturnDate);

    function renderResults() {{
      if (!results.length) {{
        resultGrid.innerHTML = '<div class="meta">조회된 결과가 없습니다. 노선을 추가하면 자동으로 최저가를 조회해 표시합니다.</div>';
        return;
      }}
      resultGrid.innerHTML = results.map(r => {{
        const minP = Number(r.min_price_krw || 0);
        const maxP = Number(r.target_price_krw || 0);
        const hasErr = r.airline === '조회 오류';
        const hit = r.price != null && r.price >= minP && r.price <= maxP;
        const badgeClass = hasErr ? 'badge-err' : (hit ? 'badge-hit' : 'badge-wait');
        const badgeText = hasErr ? '조회 오류' : (hit ? '목표 범위 도달!' : '감시 중');
        const priceHtml = r.price != null
          ? `<div class="price-val">${{fmtKrw(r.price)}}</div>`
          : `<div class="price-val" style="color:var(--muted);font-size:15px;">${{hasErr ? (r.error_msg || '날짜/노선을 확인하세요') : '조회 결과 없음'}}</div>`;
        const linksHtml = [];
        if (r.google_url) linksHtml.push(`<a class="btn-link" href="${{r.google_url}}" target="_blank" rel="noopener">구글 항공권 ↗</a>`);
        if (r.naver_url) linksHtml.push(`<a class="btn-link" href="${{r.naver_url}}" target="_blank" rel="noopener">네이버 항공권 ↗</a>`);
        return `
          <div class="card ${{hit ? 'hit' : ''}}">
            <div class="card-top">
              <strong>${{r.label}}</strong>
              <span class="badge ${{badgeClass}}">${{badgeText}}</span>
            </div>
            <div class="meta">${{r.origin}} → ${{r.destination}} · ${{r.date_str}}</div>
            ${{priceHtml}}
            <div class="meta">목표: ${{fmtRange(minP, maxP)}} · ${{r.airline || '-'}} / ${{r.stops || '-'}} / ${{r.duration || '-'}}</div>
            <div class="links">${{linksHtml.join('')}}</div>
          </div>`;
      }}).join('');
    }}

    function renderTable() {{
      watchTableBody.innerHTML = watchList.map((item, idx) => {{
        const enabled = item.enabled !== false;
        const dateStr = item.return_date ? `${{item.outbound_date}} ~ ${{item.return_date}}` : `${{item.outbound_date}} (편도)`;
        return `
          <tr>
            <td>
              <button type="button" class="badge ${{enabled ? 'badge-hit' : 'badge-off'}}" style="border:none;cursor:pointer;" onclick="toggleEnabled(${{idx}})" ${{isSaving ? 'disabled' : ''}}>
                ${{enabled ? 'ON' : 'OFF'}}
              </button>
            </td>
            <td><strong>${{item.label}}</strong><div class="meta" style="margin:0;">${{item.origin}} → ${{item.destination}}</div></td>
            <td>${{dateStr}}</td>
            <td>${{fmtRange(item.min_price_krw, item.target_price_krw)}}</td>
            <td>${{item.adults || 1}}명</td>
            <td style="white-space:nowrap;">
              <button type="button" class="btn-soft" style="padding:5px 9px;font-size:12px;" onclick="startEdit(${{idx}})" ${{isSaving ? 'disabled' : ''}}>수정</button>
              <button type="button" class="btn-danger" style="padding:5px 9px;font-size:12px;" onclick="deleteItem(${{idx}})" ${{isSaving ? 'disabled' : ''}}>삭제</button>
            </td>
          </tr>`;
      }}).join('') || '<tr><td colspan="6" style="text-align:center;color:var(--muted);padding:18px;">등록된 노선이 없습니다.</td></tr>';
    }}

    async function syncLatestWatchList() {{
      try {{
        const rawUrl = `https://raw.githubusercontent.com/${{GITHUB_OWNER}}/${{GITHUB_REPO}}/${{GITHUB_BRANCH}}/watch_list.json?t=${{Date.now()}}`;
        const res = await fetch(rawUrl, {{ cache: 'no-store' }});
        if (res.ok) {{
          const latest = await res.json();
          if (Array.isArray(latest)) {{
            watchList = latest;
            renderTable();
          }}
        }}
      }} catch (_) {{}}
    }}

    async function autoSaveToGitHub(actionLabel, retryCount = 0) {{
      const token = getToken();
      if (!token) {{
        connBox.style.display = 'block';
        showToast('상단 "자동 저장 연결"에 토큰을 한 번 입력하면 이후 자동으로 저장·재조회됩니다.', 'info');
        return false;
      }}
      if (isSaving && retryCount === 0) {{
        showToast('이전 변경을 저장 중입니다. 잠시 후 다시 눌러 주세요.', 'info');
        return false;
      }}
      const apiUrl = `https://api.github.com/repos/${{GITHUB_OWNER}}/${{GITHUB_REPO}}/contents/watch_list.json`;
      isSaving = true;
      submitBtn.disabled = true;
      renderTable();
      try {{
        showToast(`${{actionLabel}} 중... GitHub에 자동 저장하고 있습니다.`, 'info');
        let sha = undefined;
        const getRes = await fetch(apiUrl + `?ref=${{GITHUB_BRANCH}}&t=${{Date.now()}}`, {{
          cache: 'no-store',
          headers: {{ Authorization: `Bearer ${{token}}`, Accept: 'application/vnd.github+json' }}
        }});
        if (getRes.ok) {{
          const meta = await getRes.json();
          sha = meta.sha;
        }}
        const contentStr = JSON.stringify(watchList, null, 2) + '\\n';
        const contentB64 = btoa(unescape(encodeURIComponent(contentStr)));
        const putRes = await fetch(apiUrl, {{
          method: 'PUT',
          headers: {{
            Authorization: `Bearer ${{token}}`,
            Accept: 'application/vnd.github+json',
            'Content-Type': 'application/json',
          }},
          body: JSON.stringify({{
            message: `${{actionLabel}} via dashboard`,
            content: contentB64,
            branch: GITHUB_BRANCH,
            ...(sha ? {{ sha }} : {{}}),
          }}),
        }});
        if (putRes.status === 409 && retryCount < 2) {{
          return await autoSaveToGitHub(actionLabel, retryCount + 1);
        }}
        if (!putRes.ok) {{
          const errText = await putRes.text();
          throw new Error(`HTTP ${{putRes.status}}: ${{errText.slice(0, 120)}}`);
        }}
        showToast('✅ 자동 반영 완료! 약 30~60초 뒤 새로고침하면 최신 최저가가 표시됩니다.');
        return true;
      }} catch (err) {{
        showToast('자동 저장 실패: ' + err.message, 'err');
        await syncLatestWatchList();
        return false;
      }} finally {{
        isSaving = false;
        submitBtn.disabled = false;
        renderTable();
      }}
    }}

    window.toggleEnabled = async function(idx) {{
      if (isSaving) return;
      watchList[idx].enabled = !(watchList[idx].enabled !== false);
      renderTable();
      await autoSaveToGitHub('노선 ON/OFF 변경');
    }};

    window.startEdit = function(idx) {{
      if (isSaving) return;
      const it = watchList[idx];
      editIndexEl.value = String(idx);
      document.getElementById('fLabel').value = it.label || '';
      document.getElementById('fOrigin').value = it.origin || 'ICN';
      document.getElementById('fDest').value = it.destination || '';
      fOutDate.value = it.outbound_date || '';
      fRetDate.value = it.return_date || '';
      fDuration.value = it.return_date ? '' : '0';
      document.getElementById('fMinPrice').value = it.min_price_krw || 0;
      document.getElementById('fTarget').value = it.target_price_krw || '';
      document.getElementById('fAdults').value = it.adults || 1;
      submitBtn.textContent = '수정하고 즉시 반영';
      cancelEditBtn.style.display = 'inline-block';
      window.scrollTo({{ top: form.offsetTop - 16, behavior: 'smooth' }});
    }};

    window.deleteItem = async function(idx) {{
      if (isSaving) return;
      const it = watchList[idx];
      if (!confirm(`"${{it.label}}" (${{it.outbound_date}}) 노선을 삭제할까요?`)) return;
      watchList.splice(idx, 1);
      renderTable();
      await autoSaveToGitHub('노선 삭제');
    }};

    cancelEditBtn.addEventListener('click', () => {{
      editIndexEl.value = '-1';
      form.reset();
      document.getElementById('fOrigin').value = 'ICN';
      document.getElementById('fMinPrice').value = 0;
      document.getElementById('fAdults').value = 1;
      fDuration.value = '4';
      submitBtn.textContent = '추가하고 즉시 반영';
      cancelEditBtn.style.display = 'none';
    }});

    form.addEventListener('submit', async e => {{
      e.preventDefault();
      if (isSaving) return;
      const dep = fOutDate.value;
      const ret = fRetDate.value || '';
      if (ret && ret < dep) {{
        showToast('귀국일이 출발일보다 빠릅니다. 날짜를 다시 확인해 주세요.', 'err');
        return;
      }}
      const minP = Number(document.getElementById('fMinPrice').value) || 0;
      const maxP = Number(document.getElementById('fTarget').value) || 0;
      if (minP > 0 && minP > maxP) {{
        showToast('최소 가격이 최대 목표가보다 클 수 없습니다.', 'err');
        return;
      }}
      const origin = document.getElementById('fOrigin').value.trim().toUpperCase();
      const dest = document.getElementById('fDest').value.trim().toUpperCase();
      const rawLabel = document.getElementById('fLabel').value.trim();
      const autoLabel = `${{CITY_NAMES[origin] || origin}} ↔ ${{CITY_NAMES[dest] || dest}}`;

      const idx = Number(editIndexEl.value);
      const entry = {{
        label: rawLabel || autoLabel,
        origin,
        destination: dest,
        outbound_date: dep,
        return_date: ret,
        min_price_krw: minP,
        target_price_krw: maxP,
        adults: Number(document.getElementById('fAdults').value) || 1,
        enabled: idx >= 0 ? (watchList[idx].enabled !== false) : true
      }};
      if (idx >= 0) {{
        watchList[idx] = entry;
        renderTable();
        cancelEditBtn.click();
        await autoSaveToGitHub('노선 수정');
      }} else {{
        watchList.push(entry);
        renderTable();
        cancelEditBtn.click();
        await autoSaveToGitHub('노선 추가');
      }}
    }});

    document.getElementById('toggleConnBtn').addEventListener('click', () => {{
      connBox.style.display = connBox.style.display === 'block' ? 'none' : 'block';
      ghTokenInput.value = getToken();
    }});

    document.getElementById('saveTokenBtn').addEventListener('click', () => {{
      const t = ghTokenInput.value.trim();
      if (!t) {{ showToast('토큰을 입력해 주세요.', 'err'); return; }}
      localStorage.setItem('flight_gh_token', t);
      connBox.style.display = 'none';
      updateConnUI();
      showToast('자동 저장 연결 완료! 이제 노선을 추가·수정하면 바로 반영됩니다.');
    }});

    document.getElementById('clearTokenBtn').addEventListener('click', () => {{
      localStorage.removeItem('flight_gh_token');
      ghTokenInput.value = '';
      updateConnUI();
      showToast('연결이 해제되었습니다.', 'info');
    }});

    document.getElementById('refreshBtn').addEventListener('click', () => {{
      location.href = location.pathname + '?t=' + Date.now();
    }});

    updateConnUI();
    renderResults();
    renderTable();
    syncLatestWatchList();
  </script>
</body>
</html>"""


def main() -> None:
    api_key = os.environ.get("SERPAPI_KEY", "").strip()
    watch_list = load_watch_list()
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    is_manual_or_push = event_name in ("workflow_dispatch", "push")
    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    results: List[Dict[str, Any]] = []
    alerts: List[str] = []
    previews: List[str] = []

    if not api_key:
        print("[경고] SERPAPI_KEY가 비어 있어 가격 조회 없이 대시보드만 생성합니다.")
    else:
        for item in watch_list:
            if item.get("enabled") is False:
                continue

            label = item["label"]
            min_p = int(item.get("min_price_krw", 0) or 0)
            target = int(item["target_price_krw"])
            ret = str(item.get("return_date", "")).strip()
            date_str = f"{item['outbound_date']} ~ {ret}" if ret else f"{item['outbound_date']} (편도)"

            try:
                cheapest = fetch_cheapest_flight(item, api_key)
            except Exception as e:
                print(f"[오류] {label} 조회 실패: {e}")
                results.append({
                    "label": label,
                    "origin": item["origin"],
                    "destination": item["destination"],
                    "date_str": date_str,
                    "min_price_krw": min_p,
                    "target_price_krw": target,
                    "price": None,
                    "airline": "조회 오류",
                    "error_msg": str(e),
                    "stops": "-",
                    "duration": "-",
                    "google_url": build_google_flights_url(item),
                    "naver_url": build_naver_flights_url(item),
                })
                continue

            if not cheapest:
                results.append({
                    "label": label,
                    "origin": item["origin"],
                    "destination": item["destination"],
                    "date_str": date_str,
                    "min_price_krw": min_p,
                    "target_price_krw": target,
                    "price": None,
                    "airline": "-",
                    "stops": "-",
                    "duration": "-",
                    "google_url": build_google_flights_url(item),
                    "naver_url": build_naver_flights_url(item),
                })
                continue

            price = cheapest["price"]
            print(f"[조회] {label} 최저가: {price:,}원 (범위: {min_p:,} ~ {target:,}원)")

            results.append({
                "label": label,
                "origin": item["origin"],
                "destination": item["destination"],
                "date_str": date_str,
                "min_price_krw": min_p,
                "target_price_krw": target,
                "price": price,
                "airline": cheapest["airline"],
                "stops": cheapest["stops"],
                "duration": cheapest["duration"],
                "google_url": cheapest["google_url"],
                "naver_url": cheapest["naver_url"],
            })

            range_str = f"{min_p:,} ~ {target:,}원" if min_p > 0 else f"{target:,}원 이하"
            block = (
                f"✈️ {label} ({date_str})\n"
                f"• 최저가: {price:,}원 (목표: {range_str})\n"
                f"• 옵션: {cheapest['airline']} / {cheapest['stops']} / {cheapest['duration']}\n"
                f"• 구글 항공권: {cheapest['google_url']}\n"
                f"• 네이버 항공권: {cheapest['naver_url']}"
            )

            if min_p <= price <= target:
                alerts.append(block)
            elif is_manual_or_push:
                previews.append(block)

    html_out = build_dashboard_html(watch_list, results, now_str)
    PRICE_RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    PRICE_DASHBOARD_PATH.write_text(html_out, encoding="utf-8")
    PRICE_DASHBOARD_ALT_PATH.write_text(html_out, encoding="utf-8")
    print("[완료] 대시보드 생성 (docs/index.html, docs/price_dashboard.html)")

    if alerts:
        msg = f"[항공권 목표 가격 도달!] ({now_str} KST)\n\n" + "\n\n".join(alerts)
        send_telegram(msg)
    elif is_manual_or_push and previews:
        msg = (
            f"[항공권 감시 반영 완료] ({now_str} KST)\n"
            "변경된 노선의 현재 최저가를 알려드립니다.\n\n"
            + "\n\n".join(previews)
        )
        send_telegram(msg)
    else:
        print("[정보] 조건에 맞는 항공권이 없어 알림을 보내지 않습니다.")


if __name__ == "__main__":
    main()
