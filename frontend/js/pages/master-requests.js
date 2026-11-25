// Майстер · контакти клієнта й закриття роботи (Requests, A5).
document.addEventListener("alpine:init", () => {
  Alpine.data("masterRequests", () => ({
    requests: [], loaded: false, saving: false, timer: null,
    formatWindow: RF.formatWindow,
    async init() {
      const user = await RF.session.restore();
      if (user?.role !== "master") return;
      await this.load();
      this.timer = setInterval(() => document.visibilityState === "visible" && this.load(), 5000);
    },
    destroy() { clearInterval(this.timer); },
    async load() {
      try {
        const orders = await RF.api("GET", "/api/assignment/my/assignments");
        const cards = await Promise.all(orders.map(async (order) => {
          try { return await RF.api("GET", `/api/requests/requests/${order.request_id}`); }
          catch (error) {
            if (error.status === 403 || error.status === 404) return null;
            throw error;
          }
        }));
        this.requests = cards.filter((card) => card?.status === "in_progress");
        this.loaded = true;
      } catch (error) { RF.toast(RF.errorText(error)); }
    },
    async close(item) {
      if (!confirm("Завершити роботу та списати зарезервовані матеріали?")) return;
      this.saving = true;
      try {
        await RF.api("POST", `/api/requests/requests/${item.id}/close`);
        RF.toast("Роботу закрито", "success");
        await this.load();
      } catch (error) { RF.toast(RF.errorText(error)); }
      finally { this.saving = false; }
    },
  }));
});
