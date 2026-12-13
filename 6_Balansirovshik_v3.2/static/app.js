const $ = (selector) => document.querySelector(selector);
const content = $('#content');
let page = 'home';
let renderRevision = 0;
let hiddenWans = new Set();
let clientSortKey = 'wan';
let clientSortDescending = false;
const COLORS = ['#3295ed', '#20b889', '#e6a23c', '#a78bfa', '#e56b87', '#28b9c9', '#c0a45b', '#8ca3b8'];
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, character => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
}[character]));

const metric = (value, suffix = '') => {
  if (value == null || !Number.isFinite(Number(value))) {
    return '—';
  }

  return `${Number(value).toFixed(1)}${suffix}`;
};

const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));
const formatBytes = value => {
  let bytes = Math.max(0, Number(value || 0));
  const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
  let index = 0;
  while (bytes >= 1024 && index < units.length - 1) { bytes /= 1024; index++; }
  return `${bytes.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
};

async function api(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let message = await response.text();
    try { message = JSON.parse(message).detail || message; } catch (_) {}
    throw new Error(message || `HTTP ${response.status}`);
  }
  return response.json();
}
function status(wan) {
  return wan.status || (wan.online ? 'ONLINE' : 'OFFLINE');
}

function err(wan) {
  return wan.error
    ? `<div class="small red">${esc(wan.error)}</div>`
    : '';
}
function wcard(wan) {
  return `<div class="card">
    <div class="status ${wan.online ? 'green' : 'red'}"><span class="dot ${wan.online ? 'ok' : 'bad'}"></span>${esc(status(wan))}</div>
    <h3>${esc(wan.name)}</h3><div class="value">${metric(wan.scores?.score)}</div>
    <div class="muted">${esc(wan.interface)}</div>
    <div class="small">Ping ${metric(wan.metrics?.ping_ms, ' мс')} · Jitter ${metric(wan.metrics?.jitter_ms, ' мс')} · Loss ${metric(wan.metrics?.loss_percent, '%')}</div>
    <div class="wan-clients">Устройств: <b>${Number(wan.client_count || 0)}</b></div>${err(wan)}</div>`;
}
function chartCard(id = 'mainChart', title = 'Сравнение WAN по времени', defaultMetric = 'score') {
  return `<div class="card full">
    <div class="section-title"><h2>${esc(title)}</h2><span class="tag">координатный график</span></div>
    <div class="chart-controls">
      <label>Показатель <select id="${id}Metric" onchange="refreshChart('${id}')">
        <option value="score" ${defaultMetric === 'score' ? 'selected' : ''}>Score</option>
        <option value="ping_ms" ${defaultMetric === 'ping_ms' ? 'selected' : ''}>Ping, мс</option>
        <option value="jitter_ms" ${defaultMetric === 'jitter_ms' ? 'selected' : ''}>Jitter, мс</option>
        <option value="loss_percent" ${defaultMetric === 'loss_percent' ? 'selected' : ''}>Loss, %</option>
        <option value="download_mbps" ${defaultMetric === 'download_mbps' ? 'selected' : ''}>Download, Мбит/с</option>
        <option value="upload_mbps" ${defaultMetric === 'upload_mbps' ? 'selected' : ''}>Upload, Мбит/с</option>
      </select></label>
      <label>Период <input id="${id}Period" type="number" min="1" max="10080" step="1" value="30" onchange="refreshChart('${id}')"></label>
      <label>Единица <select id="${id}Unit" onchange="refreshChart('${id}')">
        <option value="seconds">секунд</option><option value="minutes" selected>минут</option>
        <option value="hours">часов</option><option value="days">дней</option><option value="weeks">недель</option>
      </select></label>
      <button class="ghost" onclick="refreshChart('${id}')">Обновить график</button>
    </div>
    <div id="${id}Legend" class="chart-legend"></div><div id="${id}" class="line-chart"></div>
    <div class="small">X — время · Y — выбранный показатель. Каждая линия соответствует WAN; наведи курсор на точку для подробностей.</div>
  </div>`;
}
function chartPeriodParams(id) {
  const value = Number($(`#${id}Period`)?.value ?? 30);
  const unit = $(`#${id}Unit`)?.value || 'minutes';
  const unitSeconds = {seconds:1, minutes:60, hours:3600, days:86400, weeks:604800};

  if (!Number.isFinite(value) || value < 1 || value > 10080) {
    throw new Error('Период должен быть от 1 до 10080 единиц.');
  }
  if (!unitSeconds[unit] || value * unitSeconds[unit] > 30 * 86400) {
    throw new Error('Максимальный период — 30 дней.');
  }

  return `period_value=${encodeURIComponent(value)}&period_unit=${encodeURIComponent(unit)}&limit=5000`;
}
function formatMoscowTime(timestamp, fallback = '') {
  const numericTimestamp = Number(timestamp);
  if (timestamp !== null && timestamp !== undefined && Number.isFinite(numericTimestamp) && numericTimestamp > 0) {
    return new Intl.DateTimeFormat('ru-RU', {
      timeZone: 'Europe/Moscow',
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit',
      hourCycle: 'h23'
    }).format(new Date(numericTimestamp * 1000));
  }

  return fallback || 'время неизвестно';
}

function formatTime(point) {
  return formatMoscowTime(point.timestamp, point.time || 'время неизвестно');
}

function metricSuffix(metricKey) {
  if (metricKey === 'ping_ms' || metricKey === 'jitter_ms') {
    return ' мс';
  }

  if (metricKey === 'loss_percent') {
    return '%';
  }

  if (metricKey.endsWith('_mbps')) {
    return ' Мбит/с';
  }

  return '';
}
function drawChart(id, history, metricKey) {
  const element = $(`#${id}`);
  if (!element) return;
  const names = [...new Set(history.flatMap(point => Object.keys(point.wans || {})))];
  const visible = names.filter(name => !hiddenWans.has(name));
  const legend = $(`#${id}Legend`);
  if (legend) legend.innerHTML = names.map((name, index) =>
    `<label class="legend-item"><input type="checkbox" ${hiddenWans.has(name) ? '' : 'checked'} onchange="toggleWan('${esc(name)}','${id}')"><i style="background:${COLORS[index % COLORS.length]}"></i>${esc(name)}</label>`
  ).join('');
  const width = 960, height = 330, left = 70, right = 22, top = 22, bottom = 54;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const values = [];
  visible.forEach(name => history.forEach(point => {
    const value = point.wans?.[name]?.[metricKey];
    if (value !== null && value !== undefined && Number.isFinite(Number(value))) values.push(Number(value));
  }));
  if (!values.length) {
    element.innerHTML = '<div class="empty">За выбранный период нет измерений. Увеличь период или дождись следующего цикла анализа.</div>';
    return;
  }
  const min = 0;
  const highestValue = values.reduce((current, value) => Math.max(current, value), 0);
  let max = metricKey === 'score' ? 100 : highestValue * 1.12;
  if (max <= min) max = 1;
  const timestamps = history.map(point => Number(point.timestamp || 0));
  const minTimestamp = Math.min(...timestamps);
  const maxTimestamp = Math.max(...timestamps);
  const x = timestamp => left + (maxTimestamp <= minTimestamp
    ? plotWidth / 2
    : ((timestamp - minTimestamp) / (maxTimestamp - minTimestamp)) * plotWidth);
  const y = value => top + (max - value) / (max - min) * plotHeight;
  let svg = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="График WAN">`;
  for (let index = 0; index <= 4; index++) {
    const value = min + (max - min) * index / 4;
    const yy = y(value);
    svg += `<line x1="${left}" y1="${yy}" x2="${width - right}" y2="${yy}" class="chart-grid"/>`;
    svg += `<text x="${left - 10}" y="${yy + 4}" text-anchor="end" class="chart-axis">${esc(metric(value, metricSuffix(metricKey)))}</text>`;
  }
  svg += `<line x1="${left}" y1="${top}" x2="${left}" y2="${height - bottom}" class="chart-axis-line"/>`;
  svg += `<line x1="${left}" y1="${height - bottom}" x2="${width - right}" y2="${height - bottom}" class="chart-axis-line"/>`;
  const tickCount = Math.min(5, Math.max(2, history.length));
  for (let tick = 0; tick < tickCount; tick++) {
    const tickTimestamp = minTimestamp + (maxTimestamp - minTimestamp) * tick / (tickCount - 1);
    const tickTime = new Date(tickTimestamp * 1000);
    const label = new Intl.DateTimeFormat('ru-RU', {
      timeZone: 'Europe/Moscow', day: '2-digit', month: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
    }).format(tickTime);
    const tickX = x(tickTimestamp);
    svg += `<line x1="${tickX}" y1="${top}" x2="${tickX}" y2="${height - bottom}" class="chart-grid chart-grid-vertical"/>`;
    svg += `<text x="${tickX}" y="${height - 14}" text-anchor="middle" class="chart-axis">${esc(label)}</text>`;
  }
  visible.forEach(name => {
    const colorIndex = names.indexOf(name);
    const points = [];
    history.forEach((point, index) => {
      const value = point.wans?.[name]?.[metricKey];
      if (value !== null && value !== undefined && Number.isFinite(Number(value))) points.push({timestamp:Number(point.timestamp || 0), value:Number(value), point});
    });
    if (!points.length) return;
    const path = points.map((point, index) => `${index ? 'L' : 'M'}${x(point.timestamp).toFixed(1)},${y(point.value).toFixed(1)}`).join(' ');
    svg += `<path d="${path}" fill="none" stroke="${COLORS[colorIndex % COLORS.length]}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>`;
    points.forEach(point => {
      const label = `${name} · ${formatTime(point.point)} · ${metric(point.value, metricSuffix(metricKey))}`;
      svg += `<circle cx="${x(point.timestamp)}" cy="${y(point.value)}" r="4" fill="${COLORS[colorIndex % COLORS.length]}" stroke="#101b27" stroke-width="1.5"><title>${esc(label)}</title></circle>`;
    });
  });
  svg += '</svg>';
  element.innerHTML = svg;
}
async function refreshChart(id) {
  try {
    const params = chartPeriodParams(id);
    const history = await api(`/api/history?${params}`);
    drawChart(id, history, $(`#${id}Metric`)?.value || 'score');
  } catch (error) {
    const element = $(`#${id}`);
    if (element) element.innerHTML = `<div class="empty red">${esc(error.message)}</div>`;
  }
}
function toggleWan(name, id) {
  if (hiddenWans.has(name)) {
    hiddenWans.delete(name);
  } else {
    hiddenWans.add(name);
  }

  refreshChart(id);
}
function speedChartCard(id) {
  return `<div class="card full">
    <div class="section-title"><h2>История ручных тестов скорости</h2><span class="tag">отдельно от Analyzer</span></div>
    <div class="chart-controls">
      <label>Показатель <select id="${id}Metric" onchange="refreshSpeedChart('${id}')">
        <option value="download_mbps">Download, Мбит/с</option>
        <option value="upload_mbps">Upload, Мбит/с</option>
        <option value="ping_ms">Ping, мс</option>
      </select></label>
      <label>Период <input id="${id}Period" type="number" min="1" max="10080" value="30" onchange="refreshSpeedChart('${id}')"></label>
      <label>Единица <select id="${id}Unit" onchange="refreshSpeedChart('${id}')">
        <option value="seconds">секунд</option>
        <option value="minutes" selected>минут</option>
        <option value="hours">часов</option>
        <option value="days">дней</option>
        <option value="weeks">недель</option>
      </select></label>
      <button class="ghost" onclick="refreshSpeedChart('${id}')">Обновить график</button>
    </div>
    <div id="${id}Legend" class="chart-legend"></div>
    <div id="${id}" class="line-chart"></div>
    <h3>Результаты тестирования</h3>
    <div id="${id}History" class="table-wrap"></div>
  </div>`;
}
function renderSpeedHistory(id, history) {
  const container = $(`#${id}History`);
  if (!container) return;

  const rows = history
    .flatMap(entry => Object.entries(entry.wans || {}).map(([wanName, result]) => ({
      timestamp: entry.timestamp,
      time: entry.time,
      wan: wanName,
      ...result
    })))
    .sort((left, right) => Number(right.timestamp || 0) - Number(left.timestamp || 0))
    .map(result => {
      const statusLabel = result.status === 'ERROR' ? 'Ошибка' : 'Успешно';
      const statusClass = result.status === 'ERROR' ? 'red' : 'green';
      return `<tr>
        <td>${esc(result.time || formatTime(result))}</td>
        <td>${esc(result.wan)}</td>
        <td>${esc(result.interface || '—')}</td>
        <td class="${statusClass}">${statusLabel}</td>
        <td>${metric(result.download_mbps, ' Мбит/с')}</td>
        <td>${metric(result.upload_mbps, ' Мбит/с')}</td>
        <td>${metric(result.ping_ms, ' мс')}</td>
        <td>${metric(result.duration_seconds, ' сек.')}</td>
        <td>${esc(result.error || '—')}</td>
      </tr>`;
    }).join('');

  container.innerHTML = `<table>
    <thead><tr><th>Время</th><th>WAN</th><th>Интерфейс</th><th>Статус</th><th>Download</th><th>Upload</th><th>Ping</th><th>Длительность</th><th>Ошибка</th></tr></thead>
    <tbody>${rows || '<tr><td colspan="9" class="empty">За выбранный период тестов нет</td></tr>'}</tbody>
  </table>`;
}

async function refreshSpeedChart(id) {
  try {
    const params = chartPeriodParams(id);
    const history = await api(`/api/speedtest/history?${params}`);
    drawChart(id, history, $(`#${id}Metric`)?.value || 'download_mbps');
    renderSpeedHistory(id, history);
  } catch (error) {
    const element = $(`#${id}`);
    const table = $(`#${id}History`);
    if (element) element.innerHTML = `<div class="empty red">${esc(error.message)}</div>`;
    if (table) table.innerHTML = '';
  }
}
function stateSpeed(result) {
  if (!result) {
    return '<div class="small muted">Скорость ещё не проверялась</div>';
  }

  if (result.status !== 'OK') {
    return `<div class="small red">${esc(result.error || 'Ошибка теста')}</div>
      <div class="small">Длительность: ${metric(result.duration_seconds, ' сек.')}</div>`;
  }

  return `<div class="speed-result">
      <b>↓ ${metric(result.download_mbps, ' Мбит/с')}</b>
      <b>↑ ${metric(result.upload_mbps, ' Мбит/с')}</b>
      <span>Ping ${metric(result.ping_ms, ' мс')}</span>
    </div>
    <div class="small">Тест: ${esc(result.tested_at || formatMoscowTime(result.timestamp))} · ${metric(result.duration_seconds, ' сек.')}</div>`;
}
async function watchSpeedProgress(done) {
  while (!done.value) {
    try {
      const status = await api('/api/speedtest/status');
      const active = Object.entries(status.progress || {});
      const element = $('#speedResults');
      if (element && active.length) {
        element.innerHTML = active.map(([wan, info]) =>
          `<p class="small"><b>${esc(wan)}</b>: ${esc(info.step || 'Выполняется')}…</p>`
        ).join('');
      }
    } catch (_) {
    }
    await wait(800);
  }
}

async function testWan(name) {
  const element = $('#speedResults');
  if (element) {
    element.innerHTML = `<p class="small">Запуск теста ${esc(name)}…</p>`;
  }

  const done = {value: false};
  const watcher = watchSpeedProgress(done);
  try {
    const result = await api(
      '/api/speedtest/' + encodeURIComponent(name),
      {method: 'POST'}
    );
    done.value = true;
    await watcher;
    await wan();

    const target = $('#speedResults');
    if (target) {
      target.innerHTML = `<div class="speed-row"><b>${esc(name)}</b>${stateSpeed(result)}</div>`;
    }
  } catch (error) {
    done.value = true;
    await watcher;
    const target = $('#speedResults');
    if (target) {
      target.innerHTML = `<p class="red">${esc(error.message)}</p>`;
    }
  }
}

async function testAll() {
  const element = $('#speedResults');
  if (element) {
    element.innerHTML = '<p class="small">Проверка всех WAN по очереди. Этапы теста будут отображаться здесь.</p>';
  }

  const done = {value: false};
  const watcher = watchSpeedProgress(done);
  try {
    const response = await api('/api/speedtest', {method: 'POST'});
    done.value = true;
    await watcher;
    await wan();

    const target = $('#speedResults');
    if (target) {
      target.innerHTML = response.results.map(result =>
        `<div class="speed-row"><b>${esc(result.wan)}</b>${stateSpeed(result)}</div>`
      ).join('');
    }
  } catch (error) {
    done.value = true;
    await watcher;
    const target = $('#speedResults');
    if (target) {
      target.innerHTML = `<p class="red">${esc(error.message)}</p>`;
    }
  }
}
function sortClients(records) {
  const sortedRecords = [...records];
  const direction = clientSortDescending ? -1 : 1;

  sortedRecords.sort((left, right) => {
    if (clientSortKey === 'wan') {
      const leftWan = left.wan || null;
      const rightWan = right.wan || null;

      if (leftWan === null && rightWan !== null) return 1;
      if (rightWan === null && leftWan !== null) return -1;
      if (leftWan === null && rightWan === null) return 0;

      return leftWan.localeCompare(rightWan, 'ru', {
        numeric: true,
        sensitivity: 'base'
      }) * direction;
    }

    const leftValue = left[clientSortKey];
    const rightValue = right[clientSortKey];

    if (['traffic_mbps', 'week_bytes'].includes(clientSortKey)) {
      const leftMissing = leftValue == null || !Number.isFinite(Number(leftValue));
      const rightMissing = rightValue == null || !Number.isFinite(Number(rightValue));

      if (leftMissing !== rightMissing) return leftMissing ? 1 : -1;
      if (leftMissing && rightMissing) return 0;

      return (Number(leftValue) - Number(rightValue)) * direction;
    }

    return String(leftValue ?? '').localeCompare(String(rightValue ?? ''), 'ru', {
      numeric: true,
      sensitivity: 'base'
    }) * direction;
  });

  return sortedRecords;
}

function sortClientRows(key) {
  clientSortKey = key;
  clients();
}

function toggleClientSort() {
  clientSortDescending = !clientSortDescending;
  clients();
}

function clientTable(records, editable = false, totals = {}) {
  records = records.map(client => ({...client, week_bytes: totals[client.ip]?.week_bytes ?? 0}));
  if (!records.length) {
    return '<div class="empty">Нет активных REACHABLE-клиентов</div>';
  }

  const rows = sortClients(records).map(client => {
    const assignmentControl = editable
      ? `<td>
          <select aria-label="Назначение WAN" onchange="assignWan('${esc(client.ip)}', this.value)">
            <option value="">${esc(client.wan || 'AUTO')}</option>
            ${window.currentWans.map(wan =>
              `<option value="${esc(wan.name)}">${esc(wan.name)}</option>`
            ).join('')}
          </select>
        </td>
        <td>
          <button class="ghost" onclick="renameClient('${esc(client.ip)}', '${esc(client.name)}')">
            Переименовать
          </button>
        </td>`
      : '';

    const usage = totals[client.ip] || {};

    return `<tr>
      <td>${esc(client.name)}</td>
      <td>${esc(client.ip)}</td>
      <td>${esc(client.mac)}</td>
      <td>${esc(client.wan || 'Не назначен')}</td>
      <td>${client.upload_mbps == null ? '—' : metric(client.upload_mbps, ' Мбит/с')}</td>
      <td>${client.download_mbps == null ? '—' : metric(client.download_mbps, ' Мбит/с')}</td>
      <td>${formatBytes(usage.hour_bytes)}</td>
      <td>${formatBytes(usage.day_bytes)}</td>
      <td>${formatBytes(usage.week_bytes)}</td>
      ${assignmentControl}
    </tr>`;
  }).join('');

  const additionalHeaders = editable
    ? '<th>Назначение</th><th>Действие</th>'
    : '';

  return `<div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>Имя</th>
          <th>IP</th>
          <th>MAC</th>
          <th>WAN</th>
          <th>Upload сейчас</th>
          <th>Download сейчас</th>
          <th>За час</th>
          <th>За день</th>
          <th>За неделю</th>
          ${additionalHeaders}
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>
  </div>`;
}

async function home() {
  const revision = renderRevision;
  const isCurrent = () => revision === renderRevision && page === 'home';

  content.innerHTML = `<div class="grid">
    <div class="card"><div class="muted">Статус роутера</div><div class="value" id="homeRouterStatus">Загрузка…</div><div class="small" id="homeSystemMessage">Получение состояния системы…</div></div>
    <div class="card"><div class="muted">WAN онлайн</div><div class="value" id="homeWanSummary">Загрузка…</div><div class="small">доступных каналов</div></div>
    <div class="card"><div class="muted">Устройства</div><div class="value" id="homeClientCount">Загрузка…</div><div class="small">REACHABLE в LAN</div></div>
    <div class="card"><div class="muted">Forwarding</div><div class="value" id="homeForwarding">Загрузка…</div><div class="small">IP forwarding</div></div>
    <div class="card full" id="homeWanCards"><div class="muted">Получение состояния WAN…</div></div>
    <div id="homeGraph" class="full"></div>
    <div class="card full"><h2>Подключённые устройства</h2><div id="homeClients"><div class="empty">Получение списка клиентов…</div></div></div>
  </div>`;

  api('/api/system').then(system => {
    if (!isCurrent()) return;
    const statusElement = $('#homeRouterStatus');
    const messageElement = $('#homeSystemMessage');
    if (statusElement) {
      statusElement.textContent = system.dry_run ? 'DRY-RUN' : 'ACTIVE';
      statusElement.className = `value ${system.dry_run ? 'yellow' : 'green'}`;
    }
    if (messageElement) {
      const errors = Array.isArray(system.errors) ? system.errors : [];
      messageElement.textContent = errors.length
        ? `${system.message}: ${errors.join('; ')}`
        : system.message;
    }
  }).catch(error => {
    if (!isCurrent()) return;
    const statusElement = $('#homeRouterStatus');
    const messageElement = $('#homeSystemMessage');
    if (statusElement) {
      statusElement.textContent = 'Ошибка';
      statusElement.className = 'value red';
    }
    if (messageElement) messageElement.textContent = `Не удалось получить состояние системы: ${error.message}`;
  });

  api('/api/wans').then(wans => {
    if (!isCurrent()) return;
    window.currentWans = wans;
    const online = wans.filter(item => item.online).length;
    const summary = $('#homeWanSummary');
    const cards = $('#homeWanCards');
    const graph = $('#homeGraph');
    if (summary) summary.textContent = `${online}/${wans.length}`;
    if (cards) cards.innerHTML = wans.length
      ? wans.map(wcard).join('')
      : '<div class="empty">WAN-интерфейсы пока не определены. Проверь настройки провайдеров.</div>';
    if (graph) graph.innerHTML = chartCard('homeChart');
    if (graph && wans.length) refreshChart('homeChart');
  }).catch(error => {
    if (!isCurrent()) return;
    const summary = $('#homeWanSummary');
    const cards = $('#homeWanCards');
    if (summary) summary.textContent = 'Ошибка';
    if (cards) cards.innerHTML = `<div class="empty red">Не удалось загрузить WAN: ${esc(error.message)}</div>`;
  });

  api('/api/routing').then(routing => {
    if (!isCurrent()) return;
    const element = $('#homeForwarding');
    if (!element) return;
    element.textContent = routing.forwarding === '1' ? 'ON' : 'OFF';
    element.className = `value ${routing.forwarding === '1' ? 'green' : 'red'}`;
  }).catch(error => {
    if (!isCurrent()) return;
    const element = $('#homeForwarding');
    if (element) {
      element.textContent = 'Ошибка';
      element.title = error.message;
    }
  });

  api('/api/clients').then(clients => {
    if (!isCurrent()) return;
    const count = $('#homeClientCount');
    const table = $('#homeClients');
    if (count) count.textContent = String(clients.length);
    if (table) table.innerHTML = clientTable(clients);
  }).catch(error => {
    if (!isCurrent()) return;
    const count = $('#homeClientCount');
    const table = $('#homeClients');
    if (count) count.textContent = '—';
    if (table) table.innerHTML = `<div class="empty red">Не удалось загрузить клиентов: ${esc(error.message)}</div>`;
  });
}
async function stats() {
  const wans = await api('/api/wans');
  window.currentWans = wans;
  content.innerHTML = `<div class="grid">${chartCard('statsChart', 'История качества WAN', 'score')}
    <div class="card full"><div class="section-title"><h2>Текущее состояние WAN</h2><a class="ghost" href="/api/export/wans.csv?period=week">Экспорт CSV</a></div><div id="statsWanCards" class="grid">${wans.map(wcard).join('')}</div></div></div>`;
  refreshChart('statsChart');
}
async function wan() {
  const wans = await api('/api/wans');
  window.currentWans = wans;
  content.innerHTML = `<div class="grid"><div class="card full"><div class="section-title"><h2>Проверка интернет-каналов</h2><span class="muted">Результаты не меняют рейтинг Analyzer</span></div>
    <div id="wanCards" class="grid">${wans.map(item => `<div class="card">
    <div class="status ${item.online ? 'green' : 'red'}"><span class="dot ${item.online ? 'ok' : 'bad'}"></span>${esc(status(item))}</div>
    <h2>${esc(item.name)}</h2><p class="muted">${esc(item.interface)} · gateway ${esc(item.gateway)} · table ${item.table}</p>
    <div class="value">${metric(item.scores.score)}</div><div class="small">Ping ${metric(item.metrics.ping_ms, ' мс')} · Jitter ${metric(item.metrics.jitter_ms, ' мс')} · Loss ${metric(item.metrics.loss_percent, '%')}</div>
    <div class="wan-clients">Подключено устройств: <b>${Number(item.client_count || 0)}</b></div>${err(item)}
    <div class="speed-actions"><button class="primary" onclick="testWan('${esc(item.name)}')" ${item.speedtest_busy ? 'disabled' : ''}>${item.speedtest_busy ? 'Тест выполняется…' : 'Проверить скорость'}</button>${stateSpeed(item.last_speedtest)}</div>
  </div>`).join('')}</div></div>
  <div class="card full"><div class="section-title"><h2>Ручная проверка скорости</h2><button class="primary" onclick="testAll()">Проверить все WAN</button></div>
    <p class="small">Тест каждого WAN привязан к его сетевому интерфейсу. Результаты не меняют рейтинг Analyzer и не запускают переключение.</p><div id="speedResults"></div></div>
  ${speedChartCard('speedChart')}</div>`;
  refreshSpeedChart('speedChart');
}

async function clients() {
  const [records, wans, usage] = await Promise.all([
    api('/api/clients'), api('/api/wans'), api('/api/clients/stats')
  ]);
  window.currentWans = wans;
  window.clientUsage = usage.clients || {};
  content.innerHTML = `<div class="card"><div class="section-title"><h2>Клиенты LAN</h2><span class="tag">Только устройства LAN</span></div>
    <div class="table-tools"><label>Сортировать по <select id="clientSort" onchange="sortClientRows(this.value)">
      <option value="wan" ${clientSortKey === 'wan' ? 'selected' : ''}>WAN</option><option value="name" ${clientSortKey === 'name' ? 'selected' : ''}>Имени</option>
      <option value="ip" ${clientSortKey === 'ip' ? 'selected' : ''}>IP</option><option value="mac" ${clientSortKey === 'mac' ? 'selected' : ''}>MAC</option>
      <option value="traffic_mbps" ${clientSortKey === 'traffic_mbps' ? 'selected' : ''}>Текущему трафику</option>
      <option value="week_bytes" ${clientSortKey === 'week_bytes' ? 'selected' : ''}>Потреблению за неделю</option></select></label>
      <button class="ghost" onclick="toggleClientSort()">${clientSortDescending ? 'По убыванию ↓' : 'По возрастанию ↑'}</button>
      <a class="ghost" href="/api/export/clients.csv?period=hour">CSV: час</a>
      <a class="ghost" href="/api/export/clients.csv?period=day">CSV: день</a>
      <a class="ghost" href="/api/export/clients.csv?period=week">CSV: неделя</a>
      <a class="ghost" href="/api/export/clients.csv?period=week&scope=overall">CSV: общий итог</a>
      <span class="small">Объём трафика сохраняется в SQLite и не пропадает после перезапуска.</span></div>
    <div id="clientTableSlot">${clientTable(records, true, window.clientUsage)}</div>
    <div class="card full"><h3>История отдельного клиента</h3><div class="field"><label>Клиент</label><select id="clientHistorySelect" onchange="refreshClientHistory()">${records.map(client => `<option value="${esc(client.ip)}">${esc(client.name)} — ${esc(client.ip)}</option>`).join('')}</select></div><div id="clientHistoryGraph" class="line-chart"><div class="empty">Выбери клиента для просмотра истории</div></div></div></div>`;
  if (records.length) await refreshClientHistory();
}

async function refreshClientHistory() {
  const selector = $('#clientHistorySelect');
  const target = $('#clientHistoryGraph');
  if (!selector || !target || !selector.value) return;
  try {
    const result = await api(`/api/clients/${encodeURIComponent(selector.value)}/history?period_value=24&period_unit=hours`);
    const points = result.points || [];
    if (!points.length) { target.innerHTML = '<div class="empty">За последние 24 часа история ещё не накоплена.</div>'; return; }
    const width = 900, height = 230, left = 55, right = 20, top = 15, bottom = 35;
    const values = points.map(item => Number(item.mbps || 0));
    const max = Math.max(1, ...values) * 1.1;
    const minTime = Number(points[0].timestamp || 0), maxTime = Number(points[points.length - 1].timestamp || minTime + 1);
    const coords = points.map(item => {
      const x = left + ((Number(item.timestamp || 0) - minTime) / Math.max(1, maxTime - minTime)) * (width - left - right);
      const y = top + (1 - Number(item.mbps || 0) / max) * (height - top - bottom);
      return {x, y, item};
    });
    const path = coords.map((point, index) => `${index ? 'L' : 'M'} ${point.x.toFixed(1)} ${point.y.toFixed(1)}`).join(' ');
    target.innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="История трафика выбранного клиента"><line x1="${left}" y1="${height-bottom}" x2="${width-right}" y2="${height-bottom}" class="chart-axis-line"/><path d="${path}" fill="none" stroke="#3295ed" stroke-width="3"/>${coords.map(point => `<circle cx="${point.x}" cy="${point.y}" r="3" fill="#3295ed"><title>${formatMoscowTime(point.item.timestamp)} · ${metric(point.item.mbps, ' Мбит/с')}</title></circle>`).join('')}<text x="${left}" y="${height-8}" class="chart-axis">24 часа</text><text x="${left}" y="15" class="chart-axis">до ${metric(max, ' Мбит/с')}</text></svg><div class="small">Точки измерений Traffic Guard, время отображается по Москве.</div>`;
  } catch (error) { target.innerHTML = `<div class="empty red">${esc(error.message)}</div>`; }
}

async function balance() {
  const config = await api('/api/config');
  const settings = config.settings, weights = config.scoring || {};
  const traffic = await api('/api/traffic').catch(() => ({available:false}));
  content.innerHTML = `<div class="grid"><div class="card full">
    <div class="section-title"><h2>Автоматическое переключение</h2><span class="tag">${settings.auto_mode ? 'AUTO' : 'MONITOR'}</span></div>
    <div class="notice">В режиме DRY-RUN реальные правила Linux не меняются.</div>
    <div class="grid"><div class="field"><label>Метод переключения</label><select id="switching_mode"><option value="margin">Разница рейтинга</option><option value="bad_cycles">Проигрыши подряд</option><option value="both">Оба условия</option></select></div>
    <div class="field"><label>Разница рейтинга</label><input id="switch_margin" type="number" step=".1" value="${settings.switch_margin}"></div>
    <div class="field"><label>Проигрышей подряд</label><input id="bad_cycles_before_switch" type="number" min="1" value="${settings.bad_cycles_before_switch}"></div>
    <div class="field"><label>Минимальный рейтинг</label><input id="minimum_score" type="number" step=".1" value="${settings.minimum_score}"></div></div>
    <hr><h3>Веса рейтинга</h3><p class="small">Значения от 0 до 100. Установи хотя бы один ненулевой вес. Неизмеренные показатели временно исключаются из расчёта.</p>
    <div class="grid">${[['ping','Ping'],['jitter','Jitter'],['loss','Потери'],['download','Download'],['upload','Upload']].map(([key,label]) => `<div class="field"><label>${label}</label><input id="${key}_weight" type="number" min="0" max="100" value="${weights[key + '_weight'] ?? 0}"></div>`).join('')}</div>
    <hr><h3>Traffic Guard — защита активных клиентов</h3>
    <div class="notice">Conntrack: ${traffic.available ? 'доступен' : 'недоступен'} · данные: ${traffic.ready ? 'готовы' : 'ожидают измерений'}${traffic.error ? ' — ' + esc(traffic.error) : ''}. При недоступной статистике обычное переключение откладывается; аварийный переход при падении WAN разрешён.</div>
    <div class="grid"><div class="field"><label>Защита активных клиентов</label><select id="traffic_guard_enabled"><option value="true">Включена</option><option value="false">Выключена</option></select></div>
    <div class="field"><label>Порог активности, Мбит/с</label><input id="traffic_switch_block_mbps" type="number" min=".1" step=".5" value="${settings.traffic_switch_block_mbps ?? 20}"></div>
    <div class="field"><label>Перераспределение простаивающих</label><select id="idle_rebalance_enabled"><option value="true">Включено</option><option value="false">Выключено</option></select></div>
    <div class="field"><label>Циклов простоя</label><input id="idle_cycles_before_rebalance" type="number" min="1" value="${settings.idle_cycles_before_rebalance ?? 3}"></div>
    <div class="field"><label>Минимальная разница загрузки, %</label><input id="rebalance_min_difference_percent" type="number" min="1" max="100" value="${settings.rebalance_min_difference_percent ?? 15}"></div>
    <div class="field"><label>Допустимое снижение рейтинга</label><input id="rebalance_max_score_loss" type="number" min="0" max="100" value="${settings.rebalance_max_score_loss ?? 10}"></div></div>
    <button class="primary" onclick="saveBalance()">Сохранить настройки</button>
  </div></div>`;
  $('#switching_mode').value = settings.switching_mode;
  $('#traffic_guard_enabled').value = String(!!settings.traffic_guard_enabled);
  $('#idle_rebalance_enabled').value = String(settings.idle_rebalance_enabled !== false);
}
async function settings() {
  const config = await api('/api/config'), settings = config.settings;
  content.innerHTML = `<div class="grid"><div class="card"><h2>Основные</h2>
    <div class="field"><label>Интервал анализа, сек</label><input id="interval_seconds" type="number" min="2" max="300" value="${settings.interval_seconds}"></div>
    <div class="field"><label>Автоматическая балансировка</label><select id="auto_mode"><option value="true">Включена</option><option value="false">Только мониторинг</option></select></div>
    <div class="field"><label>DRY-RUN</label><select id="dry_run"><option value="true">Включён — безопасно</option><option value="false">Выключен — реальные изменения</option></select></div><button class="primary" onclick="saveSettings()">Сохранить</button>
  </div><div class="card"><h2>LAN</h2><div class="small">Интерфейс: <b>${esc(config.lan.interface)}</b></div><div class="small">Адрес: <b>${esc(config.lan.address)}</b></div><div class="small">DHCP: <b>${config.lan.dhcp.enabled ? 'включён' : 'выключен'}</b></div></div>
  <div class="card full"><h2>WAN</h2><div class="table-wrap"><table><thead><tr><th>Имя</th><th>Интерфейс</th><th>Режим</th><th>Шлюз</th><th>Таблица</th><th>Ёмкость</th></tr></thead><tbody>${(config.wan || []).map(item => `<tr><td>${esc(item.name)}</td><td>${esc(item.interface)}</td><td>${esc(item.method || 'dhcp')}</td><td>${esc(item.gateway)}</td><td>${item.table}</td><td>${item.capacity_mbps || '—'} Мбит/с</td></tr>`).join('')}</tbody></table></div></div></div>`;
  $('#auto_mode').value = String(settings.auto_mode);
  $('#dry_run').value = String(settings.dry_run);
}
async function traffic() {
  content.innerHTML = `<div class="grid"><div class="card full"><div class="section-title"><h2>Traffic Guard</h2><span class="tag">Контроль LAN-клиентов</span></div>
    <p class="small">Учитываются только обнаруженные устройства LAN. Адрес роутера, трафик самого сервера и неизвестные внешние IP в статистику клиентов не попадают.</p>
    <div id="trafficGuardPage"><div class="empty">Загрузка статистики клиентов…</div></div></div></div>`;
  await refreshTrafficGuard();
}
async function refreshTrafficGuard() {
  const target = $('#trafficGuardPage');
  if (!target) return;
  try {
    const [trafficData, clientList] = await Promise.all([api('/api/traffic'), api('/api/clients')]);
    target.innerHTML = trafficGuardPanel(trafficData, clientList || []);
  } catch (error) { target.innerHTML = `<div class="empty red">${esc(error.message)}</div>`; }
}
async function diagnostics() {
  content.innerHTML = `<div class="grid"><div class="card full"><div class="section-title"><h2>Сетевая диагностика</h2><button class="ghost" onclick="refreshDiagnostics()">Повторить проверку</button></div>
    <p class="small">Проверки выполняются в режиме чтения. Настройки сети и Firewall не изменяются.</p>
    <div id="diagnosticsSummary" class="grid"></div><div id="diagnosticsChecks"><div class="empty">Проверка…</div></div></div></div>`;
  await refreshDiagnostics();
}
async function refreshDiagnostics() {
  const target = $('#diagnosticsChecks');
  if (!target) return;
  try {
    const result = await api('/api/diagnostics');
    const summary = $('#diagnosticsSummary');
    if (summary) summary.innerHTML = `<div class="card"><div class="muted">OK</div><div class="value green">${result.summary.ok}</div></div>
      <div class="card"><div class="muted">Предупреждения</div><div class="value yellow">${result.summary.warnings}</div></div>
      <div class="card"><div class="muted">Ошибки</div><div class="value red">${result.summary.errors}</div></div>`;
    target.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Проверка</th><th>Статус</th><th>Результат</th><th>Подробности</th></tr></thead><tbody>${result.checks.map(item => `<tr>
      <td>${esc(item.title)}</td><td class="${item.status === 'ok' ? 'green' : (item.status === 'warning' ? 'yellow' : 'red')}">${item.status === 'ok' ? 'OK' : (item.status === 'warning' ? 'ВНИМАНИЕ' : 'ОШИБКА')}</td>
      <td>${esc(item.message)}</td><td>${esc(item.details || '—')}</td></tr>`).join('')}</tbody></table></div>`;
  } catch (error) { target.innerHTML = `<div class="empty red">${esc(error.message)}</div>`; }
}
async function systemPage() {
  content.innerHTML = `<div class="grid"><div class="card full"><div class="section-title"><h2>Мониторинг сервера</h2><span class="tag">Ресурсы и сетевой трафик</span></div>
    <div id="systemPanel"><div class="empty">Получение нагрузки…</div></div></div></div>`;
  await refreshSystemMetrics();
}
async function refreshSystemMetrics() {
  const target = $('#systemPanel');
  if (!target) return;
  try {
    const result = await api('/api/system/metrics?period_value=60&period_unit=minutes');
    const item = result.current;
    const fmt = value => `${Number(value || 0).toFixed(1)}%`;
    const networks = Object.entries(item.interfaces || {}).map(([name, stats]) => `<tr><td>${esc(name)}</td><td>${metric(stats.rx_mbps, ' Мбит/с')}</td><td>${metric(stats.tx_mbps, ' Мбит/с')}</td></tr>`).join('');
    const history = result.history || [];
    let loadChart = '<div class="empty">История нагрузки пока накапливается.</div>';
    if (history.length > 1) {
      const width = 900, height = 220, left = 55, right = 20, top = 15, bottom = 30;
      const fields = [['cpu_percent', 'CPU'], ['ram_percent', 'RAM'], ['disk_percent', 'Диск']];
      const x = index => left + index / (history.length - 1) * (width - left - right);
      const pathFor = key => history.map((point, index) => `${index ? 'L' : 'M'} ${x(index).toFixed(1)} ${(top + (100 - Math.max(0, Math.min(100, Number(point[key] || 0)))) / 100 * (height - top - bottom)).toFixed(1)}`).join(' ');
      loadChart = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="История нагрузки сервера">${[0,25,50,75,100].map(value => { const y=top+(100-value)/100*(height-top-bottom); return `<line x1="${left}" y1="${y}" x2="${width-right}" y2="${y}" class="chart-grid"/><text x="${left-8}" y="${y+4}" text-anchor="end" class="chart-axis">${value}%</text>`; }).join('')}${fields.map(([key,label], index) => `<path d="${pathFor(key)}" fill="none" stroke="${['#3295ed','#20b889','#e6a23c'][index]}" stroke-width="2.5"><title>${label}</title></path>`).join('')}</svg><div class="small">История CPU, RAM и заполнения диска за последний час.</div>`;
    }
    target.innerHTML = `<div class="grid">
      <div class="card"><div class="muted">CPU сервера</div><div class="value">${fmt(item.cpu_percent)}</div></div>
      <div class="card"><div class="muted">RAM</div><div class="value">${fmt(item.ram_percent)}</div><div class="small">${formatBytes(item.ram_used_bytes)} / ${formatBytes(item.ram_total_bytes)}</div></div>
      <div class="card"><div class="muted">Диск /</div><div class="value">${fmt(item.disk_percent)}</div><div class="small">Свободно ${formatBytes(item.disk_free_bytes)}</div></div>
      <div class="card"><div class="muted">Время работы</div><div class="value">${Math.floor(item.uptime_seconds / 3600)} ч</div></div>
      <div class="card"><div class="muted">Процесс Балансировщика</div><div class="value">${fmt(item.process_cpu_percent)}</div><div class="small">RAM ${formatBytes(item.process_rss_bytes)}</div></div>
      <div class="card full"><h3>Скорость сетевых интерфейсов</h3><div class="table-wrap"><table><thead><tr><th>Интерфейс</th><th>RX</th><th>TX</th></tr></thead><tbody>${networks || '<tr><td colspan="3">Нет данных</td></tr>'}</tbody></table></div></div>
      <div class="card full"><h3>История нагрузки</h3>${loadChart}</div>
    </div><p class="small">История нагрузки сохраняется в SQLite. Высокая нагрузка фиксируется в журнале событий при достижении порога 90%.</p>`;
  } catch (error) { target.innerHTML = `<div class="empty red">${esc(error.message)}</div>`; }
}

function eventDetails(details) {
  if (details == null || details === '') return '';
  if (typeof details === 'string') return esc(details);
  if (Array.isArray(details)) {
    return details.map(value => `<div>${esc(value)}</div>`).join('');
  }
  if (typeof details === 'object') {
    const labels = {
      interface: 'Интерфейс', status: 'Статус', error: 'Ошибка',
      from: 'Было', to: 'Стало', duration_seconds: 'Длительность, сек.',
      download_mbps: 'Download, Мбит/с', upload_mbps: 'Upload, Мбит/с',
      ping_ms: 'Ping, мс', wan: 'WAN', tested_at: 'Время теста'
    };
    return Object.entries(details).map(([key, value]) => {
      if (value == null || typeof value === 'object') return '';
      return `<div><b>${esc(labels[key] || key)}:</b> ${esc(value)}</div>`;
    }).filter(Boolean).join('');
  }
  return esc(details);
}

function trafficGuardPanel(traffic, clients) {
  const ratesByIp = new Map(Object.entries(traffic.rates_mbps || {}).map(([ip, rate]) => [ip, Number(rate)]));
  for (const client of clients) {
    if (!ratesByIp.has(client.ip)) ratesByIp.set(client.ip, traffic.ready ? 0 : null);
  }
  const rates = [...ratesByIp.entries()]
    .map(([ip, rate]) => ({ip, rate: rate == null ? null : Number(rate)}))
    .sort((left, right) => (Number(right.rate) || 0) - (Number(left.rate) || 0));
  const clientsByIp = new Map(clients.map(client => [client.ip, client]));
  const threshold = Number(traffic.threshold_mbps ?? 20);
  const enabled = Boolean(traffic.guard_enabled);
  const available = Boolean(traffic.available);
  const ready = Boolean(traffic.ready);
  const statusClass = !available ? 'red' : (ready ? 'green' : 'yellow');
  const statusText = !available
    ? 'Сбор статистики недоступен'
    : (ready ? 'Статистика доступна' : `Сбор измерений: ${Number(traffic.samples || 0)}/2`);
  const overThresholdCount = rates.filter(item => ready && enabled && item.rate >= threshold).length;
  const rows = rates.slice(0, 30).map(item => {
    const client = clientsByIp.get(item.ip);
    const identified = Boolean(client);
    const name = identified
      ? (client.name || client.hostname || 'Имя не определено')
      : 'Клиент не определён';
    const mac = identified ? (client.mac || '—') : 'Не определён';
    const wan = identified ? (client.wan || 'Не назначен') : 'Не определён';
    const overLimit = enabled && ready && Number(item.rate || 0) >= threshold;
    const upload = traffic.upload_mbps?.[item.ip];
    const download = traffic.download_mbps?.[item.ip];
    const rowStatus = !ready ? 'Нет данных' : (!enabled ? 'Только мониторинг' : (overLimit ? 'Выше порога' : 'Ниже порога'));
    return `<tr>
      <td>${esc(name)}</td><td>${esc(item.ip)}</td><td>${esc(mac)}</td>
      <td>${esc(wan)}</td><td>${upload == null ? '—' : metric(upload, ' Мбит/с')}</td>
      <td>${download == null ? '—' : metric(download, ' Мбит/с')}</td><td>${metric(item.rate, ' Мбит/с')}</td>
      <td class="${!ready ? 'muted' : (!enabled ? 'muted' : (overLimit ? 'yellow' : 'green'))}">${rowStatus}</td>
    </tr>`;
  }).join('');

  return `<div class="guard-status-line">
      <span class="status ${statusClass}"><span class="dot ${statusClass === 'green' ? 'ok' : (statusClass === 'yellow' ? 'warn' : 'bad')}"></span>${esc(statusText)}</span>
      <span class="tag">Traffic Guard ${enabled ? 'включён' : 'выключен'}</span>
    </div>
    <div class="grid guard-summary">
      <div class="card"><div class="muted">Источник данных</div><b>${available ? 'conntrack доступен' : 'conntrack недоступен'}</b></div>
      <div class="card"><div class="muted">LAN-клиентов</div><div class="value">${clients.length}</div></div>
      <div class="card"><div class="muted">Выше порога</div><div class="value">${overThresholdCount}</div></div>
      <div class="card"><div class="muted">Порог Traffic Guard</div><div class="value">${metric(threshold, ' Мбит/с')}</div></div>
    </div>
    <p class="small">Последний замер: ${esc(formatMoscowTime(traffic.last_sample_at))} · Измерений: ${Number(traffic.samples || 0)}</p>
    ${traffic.error ? `<div class="notice red">${esc(traffic.error)}</div>` : ''}
    <p class="small">Traffic Guard использует счётчики conntrack. В статистику попадают только IP из актуального списка LAN-клиентов; внешний адрес или неизвестное устройство не приписываются клиенту.</p>
    <div class="table-wrap"><table>
      <thead><tr><th>Клиент</th><th>IP</th><th>MAC</th><th>WAN</th><th>Upload</th><th>Download</th><th>Всего</th><th>Состояние</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="8" class="empty">Нет активных LAN-клиентов.</td></tr>'}</tbody>
    </table></div>
    ${rates.length > 30 ? `<p class="small">Показаны 30 самых активных записей из ${rates.length}.</p>` : ''}`;
}

function renderEventRows(events) {
  return events.slice().reverse().map(event => {
    const details = eventDetails(event.details);
    return `<tr>
      <td>${esc(formatMoscowTime(event.timestamp, event.time || '—'))}</td>
      <td><span class="level level-${esc((event.level || 'info').toLowerCase())}">${esc(event.level || 'INFO')}</span></td>
      <td>${esc(event.event || '—')}</td>
      <td>${esc(event.description || '—')}${details ? `<details class="event-details"><summary>Технические подробности</summary>${details}</details>` : ''}</td>
      <td>${esc(event.client_name || '—')}</td>
      <td>${esc(event.client_ip || '—')}</td>
      <td>${esc(event.client_mac || '—')}</td>
      <td>${esc(event.wan || '—')}</td>
      <td>${event.traffic_mbps == null ? '—' : metric(event.traffic_mbps, ' Мбит/с')}</td>
      <td>${event.threshold_mbps == null ? '—' : metric(event.threshold_mbps, ' Мбит/с')}</td>
      <td>${esc(event.reason || '—')}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="11" class="empty">За выбранный период событий нет</td></tr>';
}

function renderSwitchHistory(switches) {
  return switches.length ? `<div class="table-wrap"><table>
    <thead><tr><th>Время (Москва)</th><th>IP</th><th>Было</th><th>Стало</th><th>Причина</th><th>Статус</th></tr></thead>
    <tbody>${switches.slice().reverse().map(item => `<tr>
      <td>${esc(item.time || '—')}</td><td>${esc(item.ip)}</td><td>${esc(item.from || '—')}</td>
      <td>${esc(item.to)}</td><td>${esc(item.reason)}</td><td>${esc(item.status)}</td>
    </tr>`).join('')}</tbody>
  </table></div>` : '<div class="empty">Переключений пока нет</div>';
}

async function refreshLogs() {
  const eventsElement = $('#eventRows');
  if (!eventsElement) return;

  try {
    const periodValue = Number($('#eventPeriod')?.value || 24);
    const periodUnit = $('#eventUnit')?.value || 'hours';
    if (!Number.isFinite(periodValue) || periodValue < 1 || periodValue > 10080) {
      throw new Error('Период должен быть от 1 до 10080 единиц.');
    }
    const query = new URLSearchParams({
      limit: '1000', period_value: String(periodValue), period_unit: periodUnit,
      level: $('#eventLevel')?.value || 'all',
      category: $('#eventCategory')?.value || 'all',
      search: $('#eventSearch')?.value || ''
    });
    const events = await api(`/api/events?${query.toString()}`);

    eventsElement.innerHTML = renderEventRows(events.events || []);
    $('#eventCount').textContent = `${events.total_events || 0} событий`;
    $('#wanErrors').innerHTML = events.errors?.length
      ? events.errors.map(message => `<p class="red">${esc(message)}</p>`).join('')
      : '<p class="green">Ошибок WAN и системы нет</p>';
    $('#switchHistory').innerHTML = renderSwitchHistory(events.switches || []);
    $('#eventsUpdated').textContent = `Обновлено: ${formatMoscowTime(Date.now() / 1000)}`;
  } catch (error) {
    eventsElement.innerHTML = `<tr><td colspan="11" class="empty red">${esc(error.message)}</td></tr>`;
  }
}

async function logs() {
  content.innerHTML = `<div class="grid">
    <div class="card full">
      <div class="section-title"><h2>Журнал событий</h2><span id="eventCount" class="tag">Загрузка…</span></div>
      <p class="small">Фильтрация по периоду, уровню важности, типу события и тексту. Время во всех таблицах показано по Москве.</p>
      <div class="chart-controls event-filters">
        <label>Период <input id="eventPeriod" type="number" min="1" max="10080" step="1" value="24"></label>
        <label>Единица <select id="eventUnit"><option value="seconds">секунд</option><option value="minutes">минут</option><option value="hours" selected>часов</option><option value="days">дней</option><option value="weeks">недель</option></select></label>
        <label>Важность <select id="eventLevel"><option value="all">Все уровни</option><option value="info">INFO</option><option value="warning">WARNING</option><option value="error">ERROR</option></select></label>
        <label>Категория <select id="eventCategory"><option value="all">Все события</option><option value="traffic_guard">Traffic Guard</option><option value="wan">WAN</option><option value="client">Клиенты</option><option value="speedtest">Speedtest</option><option value="system">Система</option></select></label>
        <label>Поиск <input id="eventSearch" type="search" placeholder="IP, WAN, описание"></label>
        <button class="ghost" onclick="refreshLogs()">Применить фильтры</button>
      </div>
      <div id="eventsUpdated" class="small muted"></div>
      <div class="table-wrap"><table>
        <thead><tr><th>Время (Москва)</th><th>Уровень</th><th>Событие</th><th>Описание</th><th>Клиент</th><th>IP</th><th>MAC</th><th>WAN</th><th>Нагрузка</th><th>Порог</th><th>Причина</th></tr></thead>
        <tbody id="eventRows"><tr><td colspan="11" class="empty">Загрузка журнала…</td></tr></tbody>
      </table></div>
    </div>
    <div class="card full">
      <h2>Ошибки WAN и системы</h2>
      <div id="wanErrors"><p class="small">Загрузка…</p></div>
    </div>
    <div class="card full">
      <h2>История назначений клиентов</h2>
      <div id="switchHistory"><div class="empty">Загрузка…</div></div>
    </div>
  </div>`;

  $('#eventPeriod').addEventListener('change', refreshLogs);
  $('#eventUnit').addEventListener('change', refreshLogs);
  $('#eventLevel').addEventListener('change', refreshLogs);
  $('#eventCategory').addEventListener('change', refreshLogs);
  $('#eventSearch').addEventListener('keydown', event => {
    if (event.key === 'Enter') refreshLogs();
  });
  await refreshLogs();
}

async function saveBalance() {
  const weights = {};
  for (const key of ['ping','jitter','loss','download','upload']) weights[key + '_weight'] = Number($('#' + key + '_weight').value);
  await api('/api/scoring', {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(weights)});
  await api('/api/settings', {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({
    switching_mode:$('#switching_mode').value,switch_margin:Number($('#switch_margin').value),
    bad_cycles_before_switch:Number($('#bad_cycles_before_switch').value),minimum_score:Number($('#minimum_score').value),
    traffic_guard_enabled:$('#traffic_guard_enabled').value === 'true',traffic_switch_block_mbps:Number($('#traffic_switch_block_mbps').value),
    idle_rebalance_enabled:$('#idle_rebalance_enabled').value === 'true',idle_cycles_before_rebalance:Number($('#idle_cycles_before_rebalance').value),
    rebalance_min_difference_percent:Number($('#rebalance_min_difference_percent').value),rebalance_max_score_loss:Number($('#rebalance_max_score_loss').value)
  })});
  await balance();
}
async function saveSettings() {
  await api('/api/settings', {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({
    interval_seconds:Number($('#interval_seconds').value),auto_mode:$('#auto_mode').value === 'true',dry_run:$('#dry_run').value === 'true'
  })});
  await settings();
}
async function renameClient(ip, current) {
  const name = prompt('Новое имя ПК:', current);
  if (name) await api('/api/clients/' + encodeURIComponent(ip) + '/name', {method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
  await clients();
}
async function assignWan(ip, wan) {
  if (!wan) return;
  try {
    const result = await api('/api/clients/' + encodeURIComponent(ip) + '/wan', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({wan})});
    alert(result.message);
  } catch (error) { alert('Ошибка: ' + error.message); }
  await clients();
}
const renders = {home, stats, wan, clients, balance, settings, logs, traffic, diagnostics, system: systemPage};
$('#nav').onclick = event => {
  const button = event.target.closest('button');
  if (!button) return;
  document.querySelectorAll('nav button').forEach(item => item.classList.remove('active'));
  button.classList.add('active'); page = button.dataset.page;
  $('#title').textContent = button.querySelector('span').textContent;
  render();
};
$('#refresh').onclick = async () => {
  try {
    if (['home', 'stats', 'wan'].includes(page)) await api('/api/analyze', {method:'POST'});
    await refreshVisiblePage();
  } catch (error) {
    const notice = document.createElement('div');
    notice.className = 'notice red';
    notice.textContent = `Ошибка обновления: ${error.message}`;
    content.prepend(notice);
  }
};

async function refreshVisiblePage() {
  if (page === 'home') {
    const revision = renderRevision;
    const [system, wans, routing, clientList] = await Promise.all([
      api('/api/system'), api('/api/wans'), api('/api/routing'), api('/api/clients')
    ]);
    if (revision !== renderRevision || page !== 'home') return;
    window.currentWans = wans;
    const routerStatus = $('#homeRouterStatus');
    if (routerStatus) { routerStatus.textContent = system.dry_run ? 'DRY-RUN' : 'ACTIVE'; routerStatus.className = `value ${system.dry_run ? 'yellow' : 'green'}`; }
    if ($('#homeSystemMessage')) $('#homeSystemMessage').textContent = system.message || '—';
    if ($('#homeWanSummary')) $('#homeWanSummary').textContent = `${wans.filter(item => item.online).length}/${wans.length}`;
    if ($('#homeWanCards')) $('#homeWanCards').innerHTML = wans.length ? wans.map(wcard).join('') : '<div class="empty">WAN не настроены</div>';
    if ($('#homeForwarding')) $('#homeForwarding').textContent = routing.forwarding === '1' ? 'ON' : 'OFF';
    if ($('#homeClientCount')) $('#homeClientCount').textContent = String(clientList.length);
    if ($('#homeClients')) $('#homeClients').innerHTML = clientTable(clientList);
    if ($('#homeChart')) await refreshChart('homeChart');
    return;
  }
  if (page === 'stats') {
    const wans = await api('/api/wans');
    window.currentWans = wans;
    if ($('#statsWanCards')) $('#statsWanCards').innerHTML = wans.map(wcard).join('');
    if ($('#statsChart')) await refreshChart('statsChart');
    return;
  }
  if (page === 'wan') {
    const wans = await api('/api/wans');
    window.currentWans = wans;
    const slot = $('#wanCards');
    if (slot && !slot.contains(document.activeElement)) {
      slot.innerHTML = wans.map(item => `<div class="card"><div class="status ${item.online ? 'green' : 'red'}"><span class="dot ${item.online ? 'ok' : 'bad'}"></span>${esc(status(item))}</div>
        <h2>${esc(item.name)}</h2><p class="muted">${esc(item.interface)} · gateway ${esc(item.gateway)} · table ${item.table}</p>
        <div class="value">${metric(item.scores.score)}</div><div class="small">Ping ${metric(item.metrics.ping_ms, ' мс')} · Jitter ${metric(item.metrics.jitter_ms, ' мс')} · Loss ${metric(item.metrics.loss_percent, '%')}</div>
        <div class="wan-clients">Подключено устройств: <b>${Number(item.client_count || 0)}</b></div>${err(item)}
        <div class="speed-actions"><button class="primary" onclick="testWan('${esc(item.name)}')" ${item.speedtest_busy ? 'disabled' : ''}>${item.speedtest_busy ? 'Тест выполняется…' : 'Проверить скорость'}</button>${stateSpeed(item.last_speedtest)}</div></div>`).join('');
    }
    if ($('#speedChart')) await refreshSpeedChart('speedChart');
    return;
  }
  if (page === 'clients') {
    const [records, usage] = await Promise.all([api('/api/clients'), api('/api/clients/stats')]);
    window.clientUsage = usage.clients || {};
    const slot = $('#clientTableSlot');
    if (slot && !slot.contains(document.activeElement)) {
      const oldScroll = slot.querySelector('.table-wrap')?.scrollLeft || 0;
      slot.innerHTML = clientTable(records, true, window.clientUsage);
      const wrapper = slot.querySelector('.table-wrap');
      if (wrapper) wrapper.scrollLeft = oldScroll;
    }
    return;
  }
  if (page === 'traffic') return refreshTrafficGuard();
  if (page === 'logs') return refreshLogs();
  if (page === 'diagnostics') return refreshDiagnostics();
  if (page === 'system') return refreshSystemMetrics();
}

async function render() {
  const revision = ++renderRevision;
  const selectedPage = page;
  content.innerHTML = '<div class="card"><div class="muted">Загрузка страницы…</div></div>';
  try {
    await renders[selectedPage]();
  } catch (error) {
    if (revision === renderRevision && selectedPage === page) {
      content.innerHTML = `<div class="card"><div class="red">Ошибка: ${esc(error.message)}</div><p class="small">Данные панели не удалось загрузить. Перейди на другую вкладку или нажми «Обновить».</p></div>`;
    }
  }
}
render();
setInterval(() => {
  refreshVisiblePage().catch(error => console.warn('Фоновое обновление:', error));
}, 10000);
