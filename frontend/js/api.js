// RepairFlow · доступ до API з браузера.
//
//   const requests = await RF.api("GET", "/api/requests/requests/my");
//   await RF.api("POST", "/api/auth/users", { email, role });
//
// Access-токен живе лише в пам'яті сторінки, refresh-токен — у cookie
// HttpOnly, недоступній JavaScript. Після перезавантаження сторінки сесія
// відновлюється мовчазним /api/auth/refresh. Кожен виклик отримує новий
// X-Correlation-Id — за ним запит знаходиться в логах усіх сервісів.
(() => {
  let accessToken = null;
  let currentUser = null;
  let refreshing = null;

  class ApiError extends Error {
    constructor(status, code, message, correlationId) {
      super(message);
      this.status = status;
      this.code = code;
      this.correlationId = correlationId;
    }
  }

  async function send(method, path, body, withToken) {
    const headers = { "X-Correlation-Id": crypto.randomUUID() };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (withToken && accessToken) headers.Authorization = `Bearer ${accessToken}`;
    return fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
    });
  }

  async function parse(response) {
    if (response.status === 204) return null;
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = null;
    }
    if (!response.ok) {
      throw new ApiError(
        response.status,
        data?.error || "http_error",
        data?.message || `Помилка ${response.status}`,
        data?.correlation_id || response.headers.get("X-Correlation-Id"),
      );
    }
    return data;
  }

  function remember(session) {
    accessToken = session.access_token;
    currentUser = session.user;
    return currentUser;
  }

  function forget() {
    accessToken = null;
    currentUser = null;
  }

  // Refresh-токен одноразовий, тож оновлення впорядковано:
  //  - у вкладці — одне на всі паралельні запити (refreshing);
  //  - між вкладками — Web Lock "rf-refresh": друга вкладка чекає, доки
  //    перша отримає нову cookie, і оновлюється вже з нею;
  //  - якщо Web Locks немає й вкладки таки зіткнулися, Auth відповідає
  //    refresh_race — повтор за пів секунди, коли нова cookie вже є.
  function refresh() {
    if (!refreshing) {
      const run = () => refreshOnce(true);
      refreshing = (navigator.locks ? navigator.locks.request("rf-refresh", run) : run()).finally(() => {
        refreshing = null;
      });
    }
    return refreshing;
  }

  async function refreshOnce(mayRetry) {
    try {
      const response = await send("POST", "/api/auth/refresh", undefined, false);
      if (response.ok) return remember(await response.json());
      const data = await response.json().catch(() => null);
      if (mayRetry && data?.error === "refresh_race") {
        await new Promise((resolve) => setTimeout(resolve, 500));
        return refreshOnce(false);
      }
    } catch {
      // мережа — сесію вважаємо втраченою так само
    }
    forget();
    return null;
  }

  // 401 → одне оновлення сесії й повтор запиту. Якщо оновити не вдалося,
  // сесію втрачено: RF.onSessionLost (layout.js) веде на сторінку входу.
  // Якщо й після оновлення 401 — це звичайна помилка запиту.
  async function api(method, path, body) {
    let response = await send(method, path, body, true);
    if (response.status === 401) {
      if (await refresh()) response = await send(method, path, body, true);
      else RF.onSessionLost?.();
    }
    return parse(response);
  }

  const session = {
    get user() {
      return currentUser;
    },
    async restore() {
      return currentUser ?? refresh();
    },
    async loginWithGoogle(credential) {
      return remember(await parse(await send("POST", "/api/auth/google", { credential }, false)));
    },
    // Вихід — лише коли Auth справді відкликав сесію. Інакше cookie лишається
    // живою, і сторінка входу одразу впустила б назад.
    async logout() {
      await parse(await send("POST", "/api/auth/logout", undefined, false));
      forget();
    },
  };

  window.RF = Object.assign(window.RF || {}, { api, session, ApiError });
})();
