// Стан сервісів: /ready кожного сервісу через шлюз.
document.addEventListener("alpine:init", () => {
  Alpine.data("statusPage", () => ({
    services: [
      { name: "auth", title: "Auth", state: "checking", detail: "" },
      { name: "requests", title: "Заявки", state: "checking", detail: "" },
      { name: "resources", title: "Ресурси", state: "checking", detail: "" },
      { name: "assignment", title: "Призначення", state: "checking", detail: "" },
      { name: "notifications", title: "Сповіщення", state: "checking", detail: "" },
    ],

    async init() {
      RF.session.restore().then((user) => {
        if (user) Alpine.store("auth").user = user;
      });
      await Promise.all(this.services.map((s) => this.check(s)));
    },

    async check(service) {
      try {
        const body = await RF.api("GET", `/api/${service.name}/ready`);
        service.state = body.ready ? "ready" : "not-ready";
        service.detail = Object.entries(body.checks).map(([k, v]) => `${k}: ${v ? "ок" : "ні"}`).join(", ");
      } catch (error) {
        service.state = error.status === 503 ? "not-ready" : "down";
        service.detail = RF.errorText(error);
      }
    },

    label(state) {
      return { ready: "готовий", "not-ready": "не готовий", down: "недоступний", checking: "перевіряю…" }[state];
    },

    badge(state) {
      return { ready: "text-bg-success", "not-ready": "text-bg-warning", down: "text-bg-danger", checking: "text-bg-secondary" }[state];
    },
  }));
});
