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
  ].join('\n');
  $('controlMsg').textContent = '리포트 생성 완료';
}

$('syncBtn').addEventListener('click', syncData);
$('reportBtn').addEventListener('click', makeReport);

loadWeather();
setInterval(loadWeather, 60000);
