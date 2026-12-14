"use strict";

const byId = (id) => document.getElementById(id);
const view = {
  health: byId("health"), book: byId("book"), bookInfo: byId("book-info"),
  create: byId("create"), repeat: byId("repeat"), paid: byId("paid"), declined: byId("declined"),
  refresh: byId("refresh"), reset: byId("reset"), feedback: byId("feedback"),
  order: byId("order-status"), reservation: byId("reservation-status"),
  before: byId("stock-before"), now: byId("stock-now"), orderId: byId("order-id"),
  paymentId: byId("payment-id"), key: byId("order-key"),
  events: byId("events"), notices: byId("notices"), requests: byId("requests"),
};
const state = {
  books: [], order: null, reservation: null, events: [], notices: [],
  before: null, available: null, key: null, outcome: null, busy: false,
};
const money = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });
const orderState = {
  PROCESSING: "Оформляется", PENDING_PAYMENT: "Ожидает оплаты",
  CONFIRMED: "Подтверждён", CANCELLED: "Отменён",
};
const reserveState = { HELD: "Удержан", COMMITTED: "Подтверждён", RELEASED: "Освобождён" };
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const activeBook = () => state.books.find((item) => item.id === view.book.value);
const isFinished = () => ["CONFIRMED", "CANCELLED"].includes(state.order?.status);

function text(tag, value, className = "") {
  const element = document.createElement(tag);
  element.textContent = value;
  if (className) element.className = className;
  return element;
}

function logRequest(method, path, status, ok) {
  const item = document.createElement("li");
  item.append(text("span", String(status), ok ? "http-code" : "http-code error"));
  item.append(text("code", method + " " + path));
  view.requests.prepend(item);
  if (view.requests.children.length > 18) view.requests.lastElementChild.remove();
}

async function request(path, { method = "GET", data, key, log = true } = {}) {
  const headers = {};
  if (data !== undefined) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  let response;
  try {
    response = await fetch(path, { method, headers, body: JSON.stringify(data), cache: "no-store" });
  } catch {
    if (log) logRequest(method, path, "—", false);
    throw new Error("Gateway не ответил. Проверь, что проект запущен.");
  }
  if (log) logRequest(method, path, response.status, response.ok);
  const body = await response.json().catch(() => undefined);
  if (!response.ok) throw new Error(body?.detail || "Ошибка HTTP " + response.status);
  if (body === undefined) throw new Error("Сервис вернул ответ в неожиданном формате.");
  return body;
}

function showStatus(element, value, labels) {
  element.textContent = value ? labels[value] + " · " + value : "—";
  element.dataset.value = value || "";
}

function draw() {
  const book = activeBook();
  const payable = state.order?.status === "PENDING_PAYMENT" && !state.outcome;
  view.book.disabled = state.busy || Boolean(state.key) || state.books.length === 0;
  view.create.disabled = state.busy || !book || state.available === null || Boolean(state.order);
  view.repeat.disabled = state.busy || !state.order;
  view.paid.disabled = state.busy || !payable;
  view.declined.disabled = state.busy || !payable;
  view.refresh.disabled = state.busy;
  view.reset.disabled = state.busy || !isFinished();
  view.bookInfo.textContent = book ? book.author + " · " + money.format(book.priceKopecks / 100) : "";
  showStatus(view.order, state.order?.status, orderState);
  showStatus(view.reservation, state.reservation?.status, reserveState);
  view.before.textContent = state.before ?? "—";
  view.now.textContent = state.available ?? "—";
  view.orderId.textContent = state.order?.id ?? "—";
  view.paymentId.textContent = state.order?.paymentId ?? "—";
  view.key.textContent = state.key ?? "—";

  const eventItems = state.events.map((event) => {
    const item = document.createElement("li");
    item.append(text("code", event.eventType));
    item.append(text("small", event.queue + " · " + (event.ack ? "обработано (ACK)" : "ожидает обработки")));
    return item;
  });
  view.events.replaceChildren(...(eventItems.length ? eventItems : [
    text("li", "События появятся после передачи результата оплаты.", "muted"),
  ]));
  view.notices.replaceChildren(...(state.notices.length
    ? state.notices.map((notice) => text("li", notice.message))
    : [text("li", "Пока записей нет.", "muted")]));
}

function message(value, error = false) {
  view.feedback.textContent = value;
  view.feedback.dataset.error = String(error);
}

async function run(action) {
  if (state.busy) return;
  state.busy = true;
  draw();
  try {
    await action();
  } catch (error) {
    message(error.message, true);
  } finally {
    state.busy = false;
    draw();
  }
}

async function readStock(log = true) {
  const book = activeBook();
  if (!book) return;
  const stock = await request("/api/v1/stock/" + encodeURIComponent(book.id), { log });
  state.available = stock.available;
}

async function loadCatalog() {
  try {
    await request("/health");
    view.health.textContent = "Gateway доступен";
    view.health.dataset.state = "ok";
  } catch (error) {
    view.health.textContent = "Gateway недоступен";
    view.health.dataset.state = "bad";
    throw error;
  }
  const catalog = await request("/api/v1/books?size=100");
  state.books = catalog.items;
  view.book.replaceChildren(...state.books.map((book) => {
    const option = text("option", book.title);
    option.value = book.id;
    return option;
  }));
  await readStock();
}

async function snapshot(log = true) {
  const orderId = state.order.id;
  const order = await request("/api/v1/orders/" + orderId, { log });
  const [reservation, events, notices] = await Promise.all([
    request("/demo/orders/" + orderId + "/reservation", { log }),
    request("/demo/orders/" + orderId + "/events", { log }),
    request("/api/v1/notifications?orderId=" + orderId, { log }),
    readStock(log),
  ]);
  Object.assign(state, { order, reservation, events, notices: notices.items });
  draw();
}

async function createOrder(repeat = false) {
  const bookId = activeBook().id;
  if (!state.key) {
    state.key = crypto.randomUUID();
    state.before = state.available;
  }
  const previous = state.order?.id;
  const order = await request("/api/v1/orders", {
    method: "POST", key: state.key, data: { bookId, quantity: 1 },
  });
  if (repeat && order.id !== previous) throw new Error("Повтор вернул другой ID заказа.");
  state.order = order;
  await snapshot(false);
  if (repeat) {
    message("Повтор вернул тот же заказ с тем же ID.");
  } else if (order.reason === "OUT_OF_STOCK") {
    message("Книга закончилась. Выбери другую книгу для нового заказа.", true);
  } else {
    message("Экземпляр зарезервирован. Передай результат оплаты.");
  }
}

function observedOutcome() {
  const expected = state.outcome === "PAID" ? "CONFIRMED" : "CANCELLED";
  if (state.order.status !== expected) return false;
  const event = expected === "CONFIRMED" ? "order.confirmed" : "payment.failed";
  return state.events.some((item) => item.eventType === event && item.ack)
    && (expected === "CANCELLED" || state.notices.length > 0);
}

async function pay(outcome) {
  await request("/api/v1/payments/" + state.order.paymentId + "/result", {
    method: "PUT", data: { result: outcome },
  });
  state.outcome = outcome;
  message("Результат записан. Ждём обработки события…");
  const until = Date.now() + 8000;
  while (Date.now() < until) {
    await snapshot(false);
    if (observedOutcome()) {
      await snapshot();
      message(outcome === "PAID"
        ? "Заказ подтверждён, резерв завершён, уведомление записано."
        : "Заказ отменён. Книга возвращена в доступный остаток.");
      return;
    }
    await delay(300);
  }
  message("Событие ещё обрабатывается. Нажми «Обновить», чтобы проверить итог.");
}

view.book.addEventListener("change", () => run(async () => {
  state.available = null;
  await readStock();
}));
view.create.addEventListener("click", () => run(() => createOrder()));
view.repeat.addEventListener("click", () => run(() => createOrder(true)));
view.paid.addEventListener("click", () => run(() => pay("PAID")));
view.declined.addEventListener("click", () => run(() => pay("DECLINED")));
view.refresh.addEventListener("click", () => run(async () => {
  if (state.order) {
    await snapshot();
    if (state.outcome && observedOutcome()) message("Итог заказа и обработка события подтверждены.");
  } else if (state.books.length) {
    await readStock();
  } else {
    await loadCatalog();
  }
}));
view.reset.addEventListener("click", () => run(async () => {
  Object.assign(state, {
    order: null, reservation: null, events: [], notices: [],
    before: null, available: null, key: null, outcome: null,
  });
  view.requests.replaceChildren();
  message("Выбери книгу и создай заказ.");
  await readStock();
}));

run(loadCatalog);
