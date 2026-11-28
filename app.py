"""
myAISky - AI Weather & Agent Monitoring Dashboard
1교시: FastAPI 미니 백엔드 + 대시보드 UI + 기상 데이터 연동 초안

실행(로컬):    uvicorn app:app --reload --host 127.0.0.1 --port 8000
실행(샌드박스): uvicorn app:app --host 0.0.0.0 --port 8000
"""

import os
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
IMAGES_DIR = BASE_DIR / "images"
KST = timezone(timedelta(hours=9))

# 기준 위치: 서울
LOCATION_NAME = "서울"
SEOUL_NX, SEOUL_NY = 60, 127          # 기상청 격자 좌표
SEOUL_LAT, SEOUL_LON = 37.5665, 126.9780

# 기상청 초단기실황 조회 (공공데이터포털 인증키 필요: 환경변수 KMA_SERVICE_KEY)
KMA_URL = "http://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst"
# 인증키 없이 쓸 수 있는 대체 공개 API
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

# 기상청 강수형태(PTY) 코드 → 한글 상태
KMA_PTY_LABEL = {
    0: "강수 없음",
    1: "비",
    2: "비/눈",
    3: "눈",
    5: "빗방울",
    6: "빗방울/눈날림",
    7: "눈날림",
}

# Open-Meteo WMO weather code → 한글 상태 (대표 구간만 매핑)
WMO_LABEL = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림",
    45: "안개", 48: "안개",
    51: "이슬비", 53: "이슬비", 55: "이슬비",
    61: "비", 63: "비", 65: "강한 비",
    71: "눈", 73: "눈", 75: "폭설",
    80: "소나기", 81: "소나기", 82: "강한 소나기",
    95: "뇌우", 96: "뇌우", 99: "뇌우",
}

# 메모리 저장소 (1교시 초안: 서버 재시작 시 초기화됨)
weather_history: deque = deque(maxlen=48)   # 온도 트렌드용
agent_logs: deque = deque(maxlen=100)       # AI 에이전트 로그


RUN_GUIDE = """
==============================================================
 myAISky 서버 실행 방법
--------------------------------------------------------------
 [1] 가상환경 생성 & 활성화 (Windows PowerShell)
     python -m venv .venv
     .\\.venv\\Scripts\\Activate.ps1

 [2] 라이브러리 설치
     pip install -r requirements.txt

 [3] (선택) 기상청 인증키 설정 - 없으면 Open-Meteo로 대체
     $env:KMA_SERVICE_KEY = "발급받은_인증키"

 [4-a] 로컬 실행 (개발 모드, 코드 변경 시 자동 재시작)
     uvicorn app:app --reload --host 127.0.0.1 --port 8000

 [4-b] 샌드박스/외부 접속 실행 (0.0.0.0 바인딩)
     uvicorn app:app --host 0.0.0.0 --port 8000

 브라우저 접속: http://127.0.0.1:8000
 API 확인:      http://127.0.0.1:8000/api/weather
==============================================================
"""


@asynccontextmanager
async def lifespan(_app: FastAPI):
    print(RUN_GUIDE)
    yield


app = FastAPI(
    title="myAISky",
    description="AI Weather & Agent Monitoring Dashboard",
    version="0.1.0",
    lifespan=lifespan,
)

# 배경 이미지 등 정적 파일 서빙: /images/sky.jpg 로 접근 가능
IMAGES_DIR.mkdir(exist_ok=True)
app.mount("/images", StaticFiles(directory=IMAGES_DIR), name="images")


# ---------------------------------------------------------------------------
# 기상 데이터 수집 함수
# ---------------------------------------------------------------------------
def fetch_kma_current(service_key: str) -> dict:
    """기상청 초단기실황 API로 서울의 현재 기온/습도/풍속/강수형태를 가져온다.

    참고: 실황은 매시 정각 기준이며 약 40분 뒤부터 제공되므로,
    현재 시각에서 40분을 뺀 시각의 base_date/base_time을 사용한다.
    serviceKey는 공공데이터포털에서 발급받은 값을 그대로 넣는다.
    """
    base = datetime.now(KST) - timedelta(minutes=40)
    params = {
        "serviceKey": service_key,
        "pageNo": 1,
        "numOfRows": 10,
        "dataType": "JSON",
        "base_date": base.strftime("%Y%m%d"),
        "base_time": base.strftime("%H00"),
        "nx": SEOUL_NX,
        "ny": SEOUL_NY,
    }
    resp = requests.get(KMA_URL, params=params, timeout=5)
    resp.raise_for_status()
    body = resp.json()["response"]
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(f"KMA 결과 코드 {body['header']['resultCode']}: {body['header']['resultMsg']}")

    items = body["body"]["items"]["item"]
    values = {item["category"]: item["obsrValue"] for item in items}
    pty = int(float(values.get("PTY", 0)))

    return {
        "source": "기상청 초단기실황",
        "status": "ok",
        "temperature": float(values["T1H"]),
        "humidity": float(values["REH"]),
        "wind_speed": float(values["WSD"]),
        "condition": KMA_PTY_LABEL.get(pty, "알 수 없음"),
        "observed_at": datetime.now(KST).isoformat(timespec="minutes"),
    }


def fetch_open_meteo_current() -> dict:
    """인증키가 필요 없는 Open-Meteo API로 현재 날씨를 가져온다 (대체 소스)."""
    params = {
        "latitude": SEOUL_LAT,
        "longitude": SEOUL_LON,
        "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
        "timezone": "Asia/Seoul",
    }
    resp = requests.get(OPEN_METEO_URL, params=params, timeout=5)
    resp.raise_for_status()
    current = resp.json()["current"]

    return {
        "source": "Open-Meteo",
        "status": "ok",
        "temperature": float(current["temperature_2m"]),
        "humidity": float(current["relative_humidity_2m"]),
        "wind_speed": float(current["wind_speed_10m"]),
        "condition": WMO_LABEL.get(int(current["weather_code"]), "알 수 없음"),
        "observed_at": current["time"],
    }


def fallback_weather(errors: list[str]) -> dict:
    """모든 외부 API가 실패했을 때 대시보드가 깨지지 않도록 하는 샘플 데이터."""
    return {
        "source": "샘플 데이터 (대체)",
        "status": "fallback",
        "temperature": 18.0,
        "humidity": 50.0,
        "wind_speed": 2.0,
        "condition": "확인 불가",
        "observed_at": datetime.now(KST).isoformat(timespec="minutes"),
        "error": "; ".join(errors) or None,
    }


def get_current_weather() -> dict:
    """현재 기상 데이터 조회 순서: 기상청(키 있을 때) → Open-Meteo → 샘플."""
    errors: list[str] = []

    service_key = os.getenv("KMA_SERVICE_KEY", "").strip()
    if service_key:
        try:
            return fetch_kma_current(service_key)
        except Exception as exc:  # 키 오류, 네트워크, 응답 형식 변화 등을 모두 포괄
            errors.append(f"KMA: {exc}")

    try:
        return fetch_open_meteo_current()
    except Exception as exc:
        errors.append(f"Open-Meteo: {exc}")

    return fallback_weather(errors)


def record_observation(weather: dict, trigger: str) -> None:
    """관측값을 트렌드 히스토리에 쌓고, AI 에이전트 로그에 남긴다."""
    time_label = datetime.now(KST).strftime("%H:%M:%S")
    weather_history.append({"time": time_label, "temperature": weather["temperature"]})

    if weather["status"] == "ok":
        level = "INFO"
        message = (
            f"{trigger} 완료 · {weather['temperature']:.1f}°C, "
            f"습도 {weather['humidity']:.0f}%, {weather['condition']} ({weather['source']})"
        )
    else:
        level = "WARN"
        message = f"{trigger} 대체 데이터 사용 · {weather.get('error') or '원인 미상'}"

    agent_logs.append({"time": time_label, "agent": "WeatherAgent", "level": level, "message": message})


# ---------------------------------------------------------------------------
# 대시보드 HTML (배경: /images/sky.jpg)
# ---------------------------------------------------------------------------
DASHBOARD_HTML = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>myAISky · Dashboard</title>
<style>
  :root {
    --cream: #F8F5EE;
    --ink: #2B2D31;
    --muted: #6B6A66;
    --accent: #B8925A;
    --charcoal: #2B2D31;
    --line: rgba(43, 45, 49, 0.12);
  }

  * { box-sizing: border-box; }

  body {
    margin: 0;
    min-height: 100vh;
    font-family: "Pretendard", "Noto Sans KR", "Malgun Gothic", system-ui, sans-serif;
    color: var(--ink);
    background-color: #7C96AD;
    background-image: url('/images/sky.jpg');
    background-size: cover;
    background-position: center;
    background-attachment: fixed;
    background-repeat: no-repeat;
  }

  .container {
    max-width: 1200px;
    margin: 0 auto;
    padding: 24px 16px 40px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .card {
    background: var(--cream);
    border-radius: 20px;
    box-shadow: 0 12px 32px rgba(20, 25, 35, 0.18);
    padding: 20px;
  }

  /* 헤더 */
  .header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
  }
  .header h1 { margin: 0; font-size: 28px; letter-spacing: -0.5px; }
  .header p { margin: 4px 0 0; color: var(--muted); font-size: 14px; }

  .badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 8px 14px;
    border-radius: 999px;
    background: var(--charcoal);
    color: #EDE8DD;
    font-size: 13px;
    font-weight: 600;
  }
  .dot {
    width: 8px; height: 8px; border-radius: 50%;
    background: #7BD389;
    box-shadow: 0 0 0 0 rgba(123, 211, 137, 0.7);
    animation: pulse 2s infinite;
  }
  @keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(123, 211, 137, 0.7); }
    70% { box-shadow: 0 0 0 8px rgba(123, 211, 137, 0); }
    100% { box-shadow: 0 0 0 0 rgba(123, 211, 137, 0); }
  }

  /* 통계 카드 */
  .stats {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 16px;
  }
  .stat .label { font-size: 13px; color: var(--muted); }
  .stat .value { font-size: 26px; font-weight: 700; margin-top: 6px; word-break: keep-all; }
  .stat .sub { font-size: 12px; color: var(--muted); margin-top: 4px; }

  /* 메인 2분할 */
  .main {
    display: grid;
    grid-template-columns: 1.4fr 1fr;
    gap: 16px;
    align-items: start;
  }
  .card h2 { margin: 0 0 14px; font-size: 17px; }

  .trend-wrap { position: relative; }
  #trend { width: 100%; height: auto; display: block; }
  .empty { color: var(--muted); font-size: 14px; text-align: center; padding: 40px 0; }

  /* 다크 에이전트 로그 패널 */
  .agent-panel {
    background: var(--charcoal);
    color: #EDE8DD;
  }
  .agent-panel h2 { color: #F3EEE3; }
  .logs {
    max-height: 320px;
    overflow-y: auto;
    font-family: Consolas, "D2Coding", monospace;
    font-size: 12.5px;
    line-height: 1.6;
  }
  .log-row {
    padding: 8px 10px;
    border-left: 2px solid var(--accent);
    margin-bottom: 6px;
    background: rgba(255, 255, 255, 0.04);
    border-radius: 6px;
    word-break: break-word;
  }

  /* 수동 제어 패널 */
  .controls { display: flex; flex-direction: column; gap: 14px; }
  .btn-row { display: flex; gap: 10px; flex-wrap: wrap; }
  button {
    font: inherit;
    font-weight: 600;
    border: 0;
    border-radius: 12px;
    padding: 11px 18px;
    cursor: pointer;
    transition: transform 0.15s ease, opacity 0.15s ease;
  }
  button:hover { transform: translateY(-1px); }
  button:disabled { opacity: 0.5; cursor: wait; transform: none; }
  .btn-primary { background: var(--charcoal); color: #F3EEE3; }
  .btn-accent { background: var(--accent); color: #fff; }
  .msg { font-size: 13px; color: var(--muted); }
  pre#report {
    margin: 0;
    white-space: pre-wrap;
    word-break: keep-all;
    background: #fff;
    border: 1px solid var(--line);
    border-radius: 12px;
    padding: 14px;
    font-size: 13px;
    line-height: 1.6;
    font-family: inherit;
  }
  pre#report:empty { display: none; }

  /* 반응형: 태블릿 / 모바일 */
  @media (max-width: 900px) {
    .main { grid-template-columns: 1fr; }
    .stats { grid-template-columns: repeat(2, 1fr); }
  }
  @media (max-width: 520px) {
    .container { padding: 16px; }
    .card { padding: 16px; border-radius: 16px; }
    .header h1 { font-size: 24px; }
    .stat .value { font-size: 22px; }
  }
</style>
</head>
<body>
<div class="container">

  <!-- 상단 헤더 -->
  <header class="card header">
    <div>
      <h1>myAISky</h1>
      <p>AI Weather &amp; Agent Monitoring Dashboard</p>
    </div>
    <div class="badge"><span class="dot"></span>24/7 Sandbox Active</div>
  </header>

  <!-- 상단 통계 카드 -->
  <section class="stats">
    <div class="card stat">
      <div class="label">현재 기온 · 서울</div>
      <div class="value" id="temp">--</div>
      <div class="sub" id="condition">불러오는 중...</div>
    </div>
    <div class="card stat">
      <div class="label">상대 습도</div>
      <div class="value" id="humidity">--</div>
      <div class="sub">Relative Humidity</div>
    </div>
    <div class="card stat">
      <div class="label">풍속</div>
      <div class="value" id="wind">--</div>
      <div class="sub">Wind Speed</div>
    </div>
    <div class="card stat">
      <div class="label">데이터 소스</div>
      <div class="value" id="source" style="font-size:18px">--</div>
      <div class="sub" id="observed">--</div>
    </div>
  </section>

  <!-- 메인 2분할 -->
  <section class="main">
    <div class="card">
      <h2>실시간 기상 데이터 분석 · 온도 트렌드</h2>
      <div class="trend-wrap">
        <svg id="trend" role="img" aria-label="온도 트렌드"></svg>
        <div class="empty" id="trendEmpty">데이터가 2개 이상 쌓이면 트렌드가 표시됩니다.</div>
      </div>
    </div>

    <div class="card agent-panel">
      <h2>AI 에이전트 실시간 로그</h2>
      <div class="logs" id="logs"></div>
    </div>
  </section>

  <!-- 하단 수동 제어 패널 -->
  <section class="card controls">
    <h2 style="margin:0">Manual Control Panel</h2>
    <div class="btn-row">
      <button class="btn-primary" id="syncBtn" type="button">데이터 동기화</button>
      <button class="btn-accent" id="reportBtn" type="button">리포트 생성</button>
    </div>
    <div class="msg" id="controlMsg">대기 중</div>
    <pre id="report"></pre>
  </section>

</div>

<script>
  const $ = (id) => document.getElementById(id);
  let lastWeather = null;

  async function loadWeather() {
    try {
      const res = await fetch('/api/weather');
      const w = await res.json();
      lastWeather = w;
      $('temp').textContent = w.temperature.toFixed(1) + '°C';
      $('humidity').textContent = Math.round(w.humidity) + '%';
      $('wind').textContent = w.wind_speed.toFixed(1) + ' m/s';
      $('condition').textContent = w.condition;
      $('source').textContent = w.source;
      $('observed').textContent = w.status === 'ok' ? '관측 시각 ' + w.observed_at : '대체 데이터 사용 중';
      await Promise.all([loadTrend(), loadLogs()]);
    } catch (err) {
      $('controlMsg').textContent = '데이터 로딩 실패: ' + err;
    }
  }

  async function loadTrend() {
    const history = await (await fetch('/api/history')).json();
    const svg = $('trend');
    const temps = history.map((p) => p.temperature);
    if (temps.length < 2) {
      svg.innerHTML = '';
      $('trendEmpty').hidden = false;
      return;
    }
    $('trendEmpty').hidden = true;

    const W = 600, H = 200, pad = 24;
    const min = Math.min(...temps), max = Math.max(...temps);
    const span = (max - min) || 1;
    const pts = temps.map((v, i) => [
      pad + i * (W - 2 * pad) / (temps.length - 1),
      H - pad - (v - min) / span * (H - 2 * pad),
    ]);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.innerHTML =
      `<polyline fill="none" stroke="#B8925A" stroke-width="3" stroke-linejoin="round" points="${pts.map(p => p.join(',')).join(' ')}"/>` +
      pts.map((p) => `<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="#2B2D31"/>`).join('');
  }

  async function loadLogs() {
    const logs = await (await fetch('/api/logs')).json();
    const box = $('logs');
    box.replaceChildren();
    logs.slice().reverse().forEach((l) => {
      const row = document.createElement('div');
      row.className = 'log-row';
      row.textContent = `[${l.time}] ${l.agent} · ${l.level} — ${l.message}`;
      box.appendChild(row);
    });
  }

  async function syncData() {
    const btn = $('syncBtn');
    btn.disabled = true;
    $('controlMsg').textContent = '동기화 중...';
    try {
      const res = await fetch('/api/sync', { method: 'POST' });
      const w = await res.json();
      await loadWeather();
      $('controlMsg').textContent = w.status === 'ok' ? '동기화 완료' : '동기화 완료 (대체 데이터)';
    } catch (err) {
      $('controlMsg').textContent = '동기화 실패: ' + err;
    } finally {
      btn.disabled = false;
    }
  }

  async function makeReport() {
    if (!lastWeather) {
      $('controlMsg').textContent = '먼저 데이터를 불러와 주세요.';
      return;
    }
    const history = await (await fetch('/api/history')).json();
    const temps = history.map((p) => p.temperature);
    const avg = temps.length ? (temps.reduce((a, b) => a + b, 0) / temps.length).toFixed(1) : '-';
    const max = temps.length ? Math.max(...temps).toFixed(1) : '-';
    const min = temps.length ? Math.min(...temps).toFixed(1) : '-';
    $('report').textContent = [
      '[myAISky 기상 리포트]',
      `관측 시각  : ${lastWeather.observed_at}`,
      `지역       : 서울`,
      `현재 기온  : ${lastWeather.temperature.toFixed(1)}°C (${lastWeather.condition})`,
      `습도 / 풍속: ${Math.round(lastWeather.humidity)}% / ${lastWeather.wind_speed.toFixed(1)} m/s`,
      `데이터 소스: ${lastWeather.source}`,
      `수집 기록  : ${temps.length}건 (평균 ${avg}°C, 최고 ${max}°C, 최저 ${min}°C)`,
    ].join('\\n');
    $('controlMsg').textContent = '리포트 생성 완료';
  }

  $('syncBtn').addEventListener('click', syncData);
  $('reportBtn').addEventListener('click', makeReport);

  loadWeather();
  setInterval(loadWeather, 60000);
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 라우트
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    """메인 대시보드 화면 (배경 이미지 포함)."""
    return DASHBOARD_HTML


@app.get("/api/weather")
def api_weather() -> dict:
    """현재 기상 데이터를 JSON으로 반환한다."""
    weather = get_current_weather()
    record_observation(weather, trigger="실시간 조회")
    return {"location": LOCATION_NAME, **weather}


@app.post("/api/sync")
def api_sync() -> dict:
    """수동 제어 패널의 '데이터 동기화': 최신 데이터를 다시 받아 기록한다."""
    weather = get_current_weather()
    record_observation(weather, trigger="수동 동기화")
    return {"location": LOCATION_NAME, **weather}


@app.get("/api/history")
def api_history() -> list[dict]:
    """온도 트렌드용 최근 관측 기록."""
    return list(weather_history)


@app.get("/api/logs")
def api_logs() -> list[dict]:
    """AI 에이전트 로그 목록."""
    return list(agent_logs)


@app.get("/health")
def health() -> dict:
    """샌드박스 상태 확인용 헬스체크."""
    return {"status": "ok", "service": "myAISky", "kma_key_set": bool(os.getenv("KMA_SERVICE_KEY"))}
