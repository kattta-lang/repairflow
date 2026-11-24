// RepairFlow · спільне для всіх сторінок: навігація за роллю, захист сторінок,
// повідомлення. Підключається після api.js і до alpine.min.js.
//
// Сторінка ролі починається так (див. js/pages/*.js):
//   document.addEventListener("alpine:init", () => {
//     Alpine.data("dispatcherPage", () => ({
//       async init() { if (!(await RF.requirePage("dispatcher"))) return; ... },
//     }));
//   });
(() => {
  const HOME = { client: "/client.html", master: "/master.html", dispatcher: "/dispatcher.html" };
  const ROLE_NAMES = { client: "Клієнт", master: "Майстер", dispatcher: "Диспетчер" };

  RF.homeFor = (role) => HOME[role] || "/";
  RF.roleName = (role) => ROLE_NAMES[role] || role;

  // Пускає на сторінку лише з потрібною роллю; інакше — на свою сторінку або на вхід.
  RF.requirePage = async (...roles) => {
    const user = await RF.session.restore();
    if (!user) {
      location.replace("/");
      return null;
    }
    if (roles.length && !roles.includes(user.role)) {
      location.replace(RF.homeFor(user.role));
      return null;
    }
    Alpine.store("auth").user = user;
    return user;
  };

  // Підписи спільних значень контракту (docs/contracts.md) — однакові на всіх сторінках.
  const WORK_TYPES = { electrical: "Електрика", plumbing: "Сантехніка", appliance: "Побутова техніка" };
  const DISTRICTS = {
    shevchenkivskyi: "Шевченківський", kyivskyi: "Київський", saltivskyi: "Салтівський",
    nemyshlianskyi: "Немишлянський", industrialnyi: "Індустріальний", slobidskyi: "Слобідський",
    osnovianskyi: "Основ'янський", kholodnohirskyi: "Холодногірський", novobavarskyi: "Новобаварський",
  };
  RF.workTypeName = (code) => WORK_TYPES[code] || code;
  RF.districtName = (code) => DISTRICTS[code] || code;

  const DAY = new Intl.DateTimeFormat("uk-UA", { day: "numeric", month: "long" });
  const TIME = new Intl.DateTimeFormat("uk-UA", { hour: "2-digit", minute: "2-digit" });
  // «1 грудня, 10:00–12:00» для інтервалу {from, to} з API.
  RF.formatWindow = (interval) => {
    if (!interval) return "—";
    const from = new Date(interval.from);
    const to = new Date(interval.to);
    const sameDay = from.toDateString() === to.toDateString();
    return sameDay
      ? `${DAY.format(from)}, ${TIME.format(from)}–${TIME.format(to)}`
      : `${DAY.format(from)}, ${TIME.format(from)} – ${DAY.format(to)}, ${TIME.format(to)}`;
  };
  RF.formatTime = (value) => (value ? `${DAY.format(new Date(value))}, ${TIME.format(new Date(value))}` : "—");

  RF.toast = (message, kind = "danger") => Alpine.store("toasts").push(message, kind);

  // Сесію втрачено посеред роботи (вихід на іншому пристрої, диспетчер
  // змінив роль чи вимкнув): на сторінку входу, а не помилки на сторінці.
  RF.onSessionLost = () => {
    if (window.Alpine) Alpine.store("auth").user = null;
    if (location.pathname !== "/") location.replace("/");
  };

  // Текст помилки для людини; код і correlation ID — щоб знайти її в логах.
  RF.errorText = (error) =>
    error instanceof RF.ApiError
      ? `${error.message} (${error.code}${error.correlationId ? ", " + error.correlationId.slice(0, 8) : ""})`
      : "Немає зв'язку із сервером";

  const NAV = `
    <nav class="navbar navbar-expand rf-nav" x-data="rfNav">
      <div class="container">
        <a class="navbar-brand" :href="home"><span class="rf-mark" aria-hidden="true"></span>RepairFlow</a>
        <template x-if="$store.auth.user">
          <div class="d-flex align-items-center gap-3 ms-auto">
            <span class="rf-role" x-text="roleName"></span>
            <span class="rf-nav-email d-none d-md-inline" x-text="$store.auth.user.email"></span>
            <button class="btn btn-outline-light btn-sm" @click="logout">Вийти</button>
          </div>
        </template>
      </div>
    </nav>
    <div class="rf-tape" aria-hidden="true"></div>`;

  const TOASTS = `
    <div class="toast-container position-fixed bottom-0 end-0 p-3" x-data>
      <template x-for="t in $store.toasts.items" :key="t.id">
        <div class="toast show align-items-center border-0" :class="'text-bg-' + t.kind" role="alert">
          <div class="d-flex">
            <div class="toast-body" x-text="t.message"></div>
            <button type="button" class="btn-close btn-close-white me-2 m-auto" @click="$store.toasts.remove(t.id)"></button>
          </div>
        </div>
      </template>
    </div>`;

  // Розмітка навігації в одному місці — сторінки мають лише <div id="rf-nav">.
  // NAV і TOASTS — сталі шаблони з коду, без даних користувача: дані
  // виводить Alpine через x-text, який екранує HTML.
  const slot = document.getElementById("rf-nav");
  if (slot) slot.outerHTML = NAV;
  document.body.insertAdjacentHTML("beforeend", TOASTS);

  document.addEventListener("alpine:init", () => {
    Alpine.store("auth", { user: null });

    let nextId = 1;
    Alpine.store("toasts", {
      items: [],
      push(message, kind) {
        const id = nextId++;
        this.items.push({ id, message, kind });
        setTimeout(() => this.remove(id), 6000);
      },
      remove(id) {
        this.items = this.items.filter((t) => t.id !== id);
      },
    });

    Alpine.data("rfNav", () => ({
      get home() {
        return this.$store.auth.user ? RF.homeFor(this.$store.auth.user.role) : "/";
      },
      get roleName() {
        return RF.roleName(this.$store.auth.user?.role);
      },
      async logout() {
        try {
          await RF.session.logout();
        } catch (error) {
          RF.toast("Не вдалося вийти: " + RF.errorText(error));
          return;
        }
        location.replace("/");
      },
    }));
  });
})();
