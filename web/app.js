'use strict';

// Клиентский портал студии «Контур».
// Вход, восстановление сеанса, выход; список заявок; новая заявка; карточка заявки
// с историей статусов и перепиской; обновление по кнопке.
//
// Серверные адреса (API.txt):
//   POST /api/login, GET /api/me, POST /api/logout            — сеанс;
//   GET  /api/requests, POST /api/requests,
//   GET  /api/requests/{id}, POST /api/requests/{id}/messages  — заявки.
// Все данные берутся с сервера. Демо-массивов и localStorage здесь нет.
// Cookie сеанса — HttpOnly: её отправляет браузер, скрипт её не читает.
// Пользовательский текст выводится только через textContent, никогда как HTML.

const $ = (id) => document.getElementById(id);

const STATUS_LABELS = { new: 'Новая', in_progress: 'В работе', done: 'Готово' };
const LIMITS = { title: [3, 80], body: [10, 2000], text: [1, 1000] }; // как на сервере
const REQUEST_TIMEOUT_MS = 8000;
const NETWORK_MESSAGE = 'Сервер не отвечает. Проверьте, что окно с сервером открыто, и повторите действие.';

const loginForm = $('login-form');
const loginInput = $('login');
const passwordInput = $('password');
const loginError = $('login-error');
const loginButton = loginForm.querySelector('button');
const logoutButton = $('logout');
const createForm = $('create-form');
const createButton = createForm.querySelector('button');
const messageForm = $('message-form');
const messageButton = messageForm.querySelector('button');
const refreshButton = $('refresh');
const listState = $('list-state');
const requestList = $('request-list');

let user = null;          // {id, label, role} — только в памяти открытой страницы
let records = [];         // список заявок с сервера
let selectedId = null;    // номер открытой заявки

const date = (seconds) => new Date(seconds * 1000).toLocaleString('ru-RU');

// --- Общие элементы ---

function showNotice(text, isError = false) {
  const notice = $('notice');
  notice.textContent = text;
  notice.dataset.error = String(isError);
}

// Проверка длины после удаления пробелов по краям — те же правила, что и на сервере.
function checkLength(value, name) {
  const [low, high] = LIMITS[name];
  const length = value.trim().length;
  if (length === 0) return 'Заполните поле. Нужно от ' + low + ' до ' + high + ' символов.';
  if (length < low || length > high) return 'Нужно от ' + low + ' до ' + high + ' символов. Сейчас: ' + length + '.';
  return '';
}

// Ошибка рядом с полем + пометка невалидного поля для вспомогательных технологий.
function setFieldError(name, message) {
  const field = $(name);
  const target = $(name + '-error');
  if (target) target.textContent = message;
  if (field) {
    if (message) { field.setAttribute('aria-invalid', 'true'); }
    else { field.removeAttribute('aria-invalid'); }
  }
}

function clearFieldErrors(names) {
  for (const name of names) setFieldError(name, '');
}

// Показывает ошибку сервера: рядом с полем, если сервер указал поле, иначе — общим сообщением.
function showError(error, form) {
  if (error.field && form && form.elements.namedItem(error.field)) {
    setFieldError(error.field, error.message);
    $(error.field).focus();
    return;
  }
  showNotice(error.message, true);
}

// Кнопка на время запроса: блокируется, показывает, что идёт запрос.
function setBusy(button, busy, label) {
  button.disabled = busy;
  button.setAttribute('aria-busy', String(busy));
  if (label) button.textContent = busy ? label : button.dataset.label;
}
function rememberLabel(button) { button.dataset.label = button.dataset.label || button.textContent; }

// --- Обращение к серверу ---

// Возвращает ответ сервера (объект JSON).
// При ошибке бросает Error: .message — текст для пользователя, .status — код ответа
// (401, 404, ...) или undefined при сетевой ошибке/тайм-ауте, .field — поле, если сервер его указал.
async function api(path, body) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let response;
  try {
    response = await fetch('/api' + path, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'same-origin', // браузер сам приложит cookie сеанса
      cache: 'no-store',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal
    });
  } catch (error) {
    const failure = new Error(NETWORK_MESSAGE);
    failure.network = true;
    throw failure;
  } finally {
    clearTimeout(timer);
  }
  let data;
  try { data = await response.json(); } catch (error) { data = {}; }
  if (!response.ok) {
    const error = new Error(data.error || 'Сервер не принял запрос (код ' + response.status + ').');
    error.status = response.status;
    error.field = data.field;
    throw error;
  }
  return data;
}

// --- Вход и выход ---

// Кабинет закрыт, все показанные данные предыдущего пользователя убраны со страницы.
function showLogin() {
  user = null;
  records = [];
  selectedId = null;
  $('dashboard').hidden = true;
  $('login-view').hidden = false;
  logoutButton.hidden = true;
  $('identity').textContent = '';
  $('user-name').textContent = '';
  passwordInput.value = '';
  requestList.replaceChildren();
  listState.textContent = '';
  listState.removeAttribute('data-error');
  $('detail').hidden = true;
  $('detail-number').textContent = '';
  $('detail-title').textContent = '';
  $('detail-body').textContent = '';
  $('detail-status').textContent = '';
  $('detail-status').hidden = true;
  $('detail-created').textContent = '';
  $('detail-updated').textContent = '';
  $('detail-error').textContent = '';
  $('history').replaceChildren();
  $('messages').replaceChildren();
  $('closed-note').hidden = true;
  $('message-form').hidden = false;
  $('create-form').reset();
  $('message-form').reset();
  clearFieldErrors(['title', 'body', 'text', 'login', 'password']);
}

function showDashboard(account) {
  user = account;
  $('login-view').hidden = true;
  $('dashboard').hidden = false;
  logoutButton.hidden = false;
  $('identity').textContent = account.label;
  $('user-name').textContent = account.label;
  $('dashboard-title').textContent = account.role === 'operator' ? 'Заявки клиентов' : 'Мои заявки';
  $('operator-hint').hidden = account.role !== 'operator';
  // Новые заявки создаёт только клиент — оператору кнопку не показываем.
  $('new-request').hidden = account.role !== 'client';
  $('create-panel').hidden = account.role !== 'client';
  $('detail').hidden = true;
  clearFieldErrors(['login', 'password']);
  passwordInput.value = '';
}

// Сеанс закончился (401 на любом запросе кроме входа): закрываем кабинет и данные.
function sessionEnded() {
  showLogin();
  showNotice('Сеанс закончился. Войдите в портал заново.', true);
  loginInput.focus();
}

// --- Список заявок ---

function renderList() {
  requestList.replaceChildren();
  listState.removeAttribute('data-error');
  // Фильтр применяется только к списку, который сервер уже ограничил по сеансу.
  const filter = $('filter').value;
  const visible = filter ? records.filter((r) => r.status === filter) : records;
  if (!records.length) {
    listState.textContent = 'Заявок пока нет. Создайте первую заявку.';
    return;
  }
  if (!visible.length) {
    listState.textContent = 'Заявок со статусом «' + (STATUS_LABELS[filter] || filter) + '» пока нет. Выберите «Все статусы».';
    return;
  }
  listState.textContent = 'Заявок: ' + visible.length + (filter ? ' со статусом «' + (STATUS_LABELS[filter] || filter) + '»' : '') + '. Нажмите на заявку, чтобы открыть её.';
  for (const r of visible) {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'request-item';
    button.setAttribute('aria-current', String(r.id === selectedId));
    button.dataset.id = r.id;

    const number = document.createElement('span');
    number.className = 'number';
    number.textContent = '№' + r.id;
    const title = document.createElement('strong');
    title.textContent = r.title;
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.dataset.status = r.status;
    badge.textContent = STATUS_LABELS[r.status] || r.status;
    const meta = document.createElement('small');
    meta.textContent = 'Изменена: ' + date(r.updated_at);

    button.append(number, title, badge, meta);
    button.addEventListener('click', () => openRequest(r.id));
    li.append(button);
    requestList.append(li);
  }
}

// Подсветка выбранной заявки без пересоздания кнопок: пересоздание сбросило бы
// фокус клавиатуры с кнопки, на которой нажали Enter, и фокус уходил в начало страницы.
function markSelected() {
  for (const button of requestList.querySelectorAll('.request-item')) {
    button.setAttribute('aria-current', String(Number(button.dataset.id) === selectedId));
  }
}

function retryButton(label, action) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = label;
  button.addEventListener('click', action);
  return button;
}

// Загружает список с сервера. При ошибке ввод в формах не трогаем.
async function loadRequests() {
  listState.textContent = 'Загружаем список…';
  requestList.replaceChildren();
  try {
    const data = await api('/requests');
    records = data.requests;
    renderList();
    return true;
  } catch (error) {
    records = [];
    requestList.replaceChildren();
    if (error.status === 401) { sessionEnded(); return false; }
    listState.dataset.error = 'true';
    listState.textContent = error.message;
    listState.append(' ');
    listState.append(retryButton('Повторить', () => loadRequests()));
    return false;
  }
}

// --- Создание заявки ---

function showCreate() {
  selectedId = null;
  $('detail').hidden = true;
  $('create-panel').hidden = false;
  markSelected();
  $('title').focus();
}

$('new-request').addEventListener('click', showCreate);

createForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  clearFieldErrors(['title', 'body']);
  showNotice('');

  // Сначала проверяем на странице — чтобы подсказать до обращения к серверу.
  const title = $('title').value;
  const body = $('body').value;
  const titleProblem = checkLength(title, 'title');
  const bodyProblem = checkLength(body, 'body');
  if (titleProblem || bodyProblem) {
    setFieldError('title', titleProblem);
    setFieldError('body', bodyProblem);
    $(titleProblem ? 'title' : 'body').focus();
    return;
  }

  rememberLabel(createButton);
  setBusy(createButton, true, 'Создаём…');
  try {
    // Сервер сам задаёт владельца и начальный статус — передаём только тему и описание.
    const data = await api('/requests', { title: title.trim(), body: body.trim() });
    createForm.reset();
    showNotice('Заявка №' + data.id + ' сохранена.');
    await loadRequests();
    await openRequest(data.id);
  } catch (error) {
    if (error.status === 401) { sessionEnded(); return; }
    showError(error, createForm); // текст в полях остаётся
  } finally {
    setBusy(createButton, false);
  }
});

// --- Просмотр заявки ---

async function openRequest(id) {
  selectedId = id;
  const detail = $('detail');
  detail.hidden = false;
  detail.setAttribute('aria-busy', 'true');
  $('create-panel').hidden = true;
  $('detail-error').textContent = '';
  markSelected(); // подсветить выбранную, не трогая фокус в списке
  $('detail-number').textContent = 'Загружаем…';
  $('detail-title').textContent = 'Загружаем…';
  $('detail-body').textContent = '';
  $('detail-status').textContent = '';
  $('detail-status').hidden = true;
  $('detail-created').textContent = '';
  $('detail-updated').textContent = '';
  $('history').replaceChildren();
  $('messages').replaceChildren();
  $('message-form').hidden = true;
  $('closed-note').hidden = true;
  // Карточка не имеет своих полей — сразу переводим фокус на неё саму,
  // не дожидаясь ответа сервера: так фокус с клавиатуры не теряется,
  // а Tab после открытия идёт дальше по карточке, а не с начала страницы.
  detail.focus({ preventScroll: true });
  detail.scrollIntoView({ block: 'start', behavior: 'smooth' });

  try {
    const data = await api('/requests/' + id);
    renderRequest(data);
  } catch (error) {
    $('detail-title').textContent = 'Не удалось открыть заявку';
    $('detail-body').textContent = '';
    if (error.status === 401) { sessionEnded(); return; }
    $('detail-error').textContent = error.message;
    if (error.status === 404) await loadRequests(); // заявка больше недоступна
    $('detail-error').append(' ', retryButton('Повторить', () => openRequest(id)));
    detail.focus();
  } finally {
    detail.removeAttribute('aria-busy');
  }
}

// Показывает заявку со списком: request, messages и history — всё с сервера.
function renderRequest(data) {
  const request = data.request;
  $('detail-number').textContent = 'Заявка №' + request.id;
  $('detail-title').textContent = request.title;
  $('detail-body').textContent = request.body;
  const badge = $('detail-status');
  badge.hidden = false;
  badge.textContent = STATUS_LABELS[request.status] || request.status;
  badge.dataset.status = request.status;
  $('detail-created').textContent = date(request.created_at);
  $('detail-updated').textContent = date(request.updated_at);

  // История статусов. Клиент только читает её — статус меняет оператор.
  const history = $('history');
  history.replaceChildren();
  for (const h of data.history) {
    const li = document.createElement('li');
    li.textContent = (STATUS_LABELS[h.status] || h.status) + ' · ' + h.actor_label + ' · ' + date(h.created_at);
    history.append(li);
  }

  // Сообщения: автор, текст, время.
  const messages = $('messages');
  messages.replaceChildren();
  if (!data.messages.length) {
    const p = document.createElement('p');
    p.className = 'hint';
    p.textContent = 'Сообщений пока нет. Задайте вопрос по этой заявке.';
    messages.append(p);
  }
  for (const m of data.messages) {
    const article = document.createElement('article');
    article.className = 'message';
    const who = document.createElement('p');
    who.className = 'author';
    who.textContent = m.author_label + (m.author_role === 'operator' ? ' (оператор)' : '');
    const text = document.createElement('p');
    text.className = 'user-text';
    text.textContent = m.text;
    const time = document.createElement('small');
    time.textContent = date(m.created_at);
    article.append(who, text, time);
    messages.append(article);
  }

  const closed = request.status === 'done';
  $('message-form').hidden = closed;
  $('closed-note').hidden = !closed;
}

// --- Отправка сообщения ---

messageForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  clearFieldErrors(['text']);
  showNotice('');

  const text = $('text').value;
  const problem = checkLength(text, 'text');
  if (problem) {
    setFieldError('text', problem);
    $('text').focus();
    return;
  }

  rememberLabel(messageButton);
  setBusy(messageButton, true, 'Отправляем…');
  try {
    // Сервер сам подставит автора и заявку — передаём только текст.
    await api('/requests/' + selectedId + '/messages', { text: text.trim() });
    $('text').value = ''; // очищаем только после успешного сохранения
    showNotice('Сообщение сохранено.');
    await openRequest(selectedId);
  } catch (error) {
    if (error.status === 401) { sessionEnded(); return; }
    if (error.status === 404 || error.status === 409) {
      // Заявка недоступна или завершена — показываем текст сервера и обновляем карточку.
      setFieldError('text', error.message);
      await openRequest(selectedId);
    } else {
      showError(error, messageForm); // при сетевой ошибке текст в поле сохраняется
    }
  } finally {
    setBusy(messageButton, false);
  }
});

// Фильтр списка: меняет только отображение уже полученных с сервера заявок.
// Выбранный фильтр записывается в адрес страницы (#new, #in_progress, #done),
// чтобы пережить F5; это не хранилище и не cookie, данных входа в нём нет.
const FILTER_STATUSES = ['new', 'in_progress', 'done'];
function restoreFilter() {
  const hash = location.hash.slice(1);
  $('filter').value = FILTER_STATUSES.includes(hash) ? hash : '';
}
$('filter').addEventListener('change', () => {
  const value = $('filter').value;
  if (value) location.hash = value; else history.replaceState(null, '', location.pathname + location.search);
  renderList();
});
window.addEventListener('hashchange', () => { restoreFilter(); renderList(); });
restoreFilter();

// --- Кнопка «Обновить»: заново получает список, а для открытой заявки —
// статус, сообщения и историю. Текст в формах при этом не трогаем. ---
refreshButton.addEventListener('click', async () => {
  rememberLabel(refreshButton);
  setBusy(refreshButton, true, 'Обновляем…');
  showNotice('Обновляем…');
  try {
    const ok = await loadRequests();
    if (!ok) { showNotice('Не удалось обновить список. Нажмите «Повторить» в списке или «Обновить» ещё раз.', true); return; }
    if (selectedId !== null) {
      if (records.some((r) => r.id === selectedId)) await openRequest(selectedId);
      else {
        selectedId = null;
        $('detail').hidden = true;
        showNotice('Открытая заявка больше недоступна.', true);
      }
    }
    if (user) showNotice('Данные обновлены.');
  } finally {
    setBusy(refreshButton, false);
  }
});

// --- Вход и выход: действия ---

loginForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  clearFieldErrors(['login', 'password']);
  rememberLabel(loginButton);
  setBusy(loginButton, true, 'Входим…');
  try {
    const data = await api('/login', { login: loginInput.value.trim(), password: passwordInput.value });
    showDashboard(data.user);
    showNotice('Вход выполнен.');
    await loadRequests();
  } catch (error) {
    loginError.textContent = error.message;
    // Сервер ответил (пароль неверен, слишком много попыток) — пароль вводим заново.
    // При сетевой ошибке ввод в полях сохраняется.
    if (error.status) { passwordInput.value = ''; setFieldError('password', 'Проверьте пароль.'); }
    passwordInput.focus();
  } finally {
    setBusy(loginButton, false);
  }
});

logoutButton.addEventListener('click', async () => {
  rememberLabel(logoutButton);
  setBusy(logoutButton, true, 'Выходим…');
  try {
    await api('/logout', {});
    showLogin();
    showNotice('Вы вышли из портала. Сеанс отозван на сервере.');
    loginInput.focus();
  } catch (error) {
    if (error.status === 401) { sessionEnded(); return; }
    showNotice(error.message + ' Нажмите «Выйти» ещё раз, когда сервер заработает.', true);
  } finally {
    setBusy(logoutButton, false);
  }
});

// При открытии страницы проверяем сеанс: действующий — восстанавливаем кабинет,
// при 401 показываем вход, при сетевой ошибке — вход и подсказку.
showNotice('Проверяем вход…');
api('/me')
  .then(async (data) => {
    showDashboard(data.user);
    showNotice('');
    await loadRequests();
  })
  .catch((error) => {
    showLogin();
    if (error.status === 401) showNotice('');
    else showNotice(error.message + ' Когда сервер будет запущен, обновите страницу.', true);
  });
