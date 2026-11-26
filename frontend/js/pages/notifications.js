document.addEventListener("alpine:init", () => {
  Alpine.data("notificationsSection", () => ({
    items: [], error: "", timer: null, formatTime: RF.formatTime,
    async init() {
      if (!await RF.session.restore()) return;
      await this.load();
      this.timer = setInterval(() => document.visibilityState === "visible" && this.load(), 10000);
    },
    destroy() { clearInterval(this.timer); },
    async load() {
      try { this.items = await RF.api("GET", "/api/notifications/my"); this.error = ""; }
      catch { this.error = "Сповіщення тимчасово недоступні."; }
    },
  }));
});
