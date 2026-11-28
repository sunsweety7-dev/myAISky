"""
myAISky - AI Weather & Agent Monitoring Dashboard (backend)

실행(로컬):   run.bat  (프로젝트 루트에서 더블클릭 또는 실행)
직접 실행:    python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
"""

import os
import sqlite3
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BACKEND_DIR = Path(__file__).resolve().parent            # backend/
PROJECT_DIR = BACKEND_DIR.parent                         # 프로젝트 루트
FRONTEND_DIR = PROJECT_DIR / "frontend"                  # HTML / CSS / JS / images
DB_PATH = BACKEND_DIR / "weather_logs.db"                # SQLite DB (자동 생성)
KST = timezone(timedelta(hours=9))

# 기준 위치: 서울
LOCATION_NAME = "서울"
SEOUL_NX, SEOUL_NY = 55, 127          # 기상청 격자 좌표 (요구사항 기준)
SEOUL_LAT, SEOUL_LON = 37.5665, 126.9780

# 기상청 초단기실황 조회 (환경변수 KMA_SERVICE_KEY 필요)
KMA_URL = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst"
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

# 메모리 저장소 (서버 재시작 시 초기화됨)
weather_history: deque = deque(maxlen=48)   # 온도 트렌드용
agent_logs: deque = deque(maxlen=100)       # AI 에이전트 로그


RUN_GUIDE = """
==============================================================
 myAISky 서버 실행 방법
--------------------------------------------------------------
 [1] 가상환경 생성 & 활성화 (Windows PowerShell, 최초 1회)
     python -m venv .venv
     .\\.venv\\Scripts\\Activate.ps1

 [2] 라이브러리 설치 (최초 1회)
     pip install -r requirements.txt

 [3] (선택) 기상청 인증키 설정 - 없으면 Open-Meteo로 대체
     $env:KMA_SERVICE_KEY = "발급받은_인증키"

 [4] 서버 실행
     run.bat 더블클릭  (또는 프로젝트 루트에서 run.bat 실행)

 브라우저 접속: http://127.0.0.1:8000
 API 확인:      http://127.0.0.1:8000/api/weather
==============================================================
"""


@asynccontextmanager
async def lifespan(_app: FastAPI):
    print(RUN_GUIDE)
    init_db()
    yield


app = FastAPI(
    title="myAISky",
    description="AI Weather & Agent Monitoring Dashboard",
    version="0.2.0",
    lifespan=lifespan,
)

# 프론트엔드 정적 파일 서빙: /static/style.css, /static/app.js, /static/images/sky.jpg
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


# ---------------------------------------------------------------------------
# SQLite 적재 허브 (backend/weather_logs.db · weather_logs 테이블)
# ---------------------------------------------------------------------------
def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """DB 파일과 weather_logs 테이블이 없으면 자동 생성한다.

    timestamp는 UNIQUE: 같은 관측 시각이 두 번 들어가지 않도록 막는다.
    """
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS weather_logs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                temperature REAL NOT NULL,      -- 기온 T1H (°C)
                condition   TEXT NOT NULL,      -- 날씨 상태 (강수형태 라벨)
                timestamp   TEXT NOT NULL UNIQUE -- 기상청 관측 기준 시각 (KST, YYYY-MM-DD HH:00)
            )
            """
        )
    conn.close()


def save_weather_log(temperature: float, condition: str, timestamp: str) -> bool:
    """관측값을 weather_logs에 INSERT한다 (파라미터 바인딩으로 SQL 주입 방지).

    같은 timestamp가 이미 있으면 무시한다. Returns: 새로 저장되었으면 True.
    """
    with _connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO weather_logs (temperature, condition, timestamp) VALUES (?, ?, ?)",
            (float(temperature), str(condition), str(timestamp)),
        )
        saved = cur.rowcount == 1
    conn.close()
    return saved


def query_weather_logs(limit: int = 50) -> list[dict]:
    """최근 적재 기록을 최신순으로 반환한다."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, temperature, condition, timestamp FROM weather_logs ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 기상 데이터 수집 함수
# ---------------------------------------------------------------------------
def fetch_kma_current(service_key: str) -> dict:
    """기상청 초단기실황 API로 서울의 현재 기온/습도/풍속/강수형태를 가져온다.

    실황은 매시 정각 기준이며 약 40분 뒤부터 제공되므로,
    현재 시각에서 40분을 뺀 시각의 base_date/base_time을 사용한다.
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
        "timestamp": f"{base.strftime('%Y-%m-%d')} {base.strftime('%H')}:00",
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
    """관측값을 트렌드 히스토리에 쌓고, 기상청 실황은 DB에 적재하고, 에이전트 로그에 남긴다."""
    time_label = datetime.now(KST).strftime("%H:%M:%S")
    weather_history.append({"time": time_label, "temperature": weather["temperature"]})

    if weather["status"] == "ok" and weather["source"].startswith("기상청"):
        if save_weather_log(weather["temperature"], weather["condition"], weather["timestamp"]):
            trigger = f"{trigger} · DB 저장"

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
# 라우트
# ---------------------------------------------------------------------------
@app.get("/")
def dashboard() -> FileResponse:
    """메인 대시보드 화면 (frontend/index.html)."""
    return FileResponse(FRONTEND_DIR / "index.html")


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


@app.get("/api/weather/logs")
def api_weather_logs(limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    """SQLite(weather_logs)에 적재된 기상 기록을 최신순으로 조회한다."""
    return query_weather_logs(limit)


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
