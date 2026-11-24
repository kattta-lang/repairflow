// Майстер · видані наряди: прийняти або відмовитися (сервіс Призначення, K8).
document.addEventListener("alpine:init", () => {
  Alpine.data("masterOrders", () => ({
    orders: [],
    loaded: false,
    saving: false,
    rejecting: null,
    reason: "",
    workTypeName: RF.workTypeName,
    districtName: RF.districtName,
    formatWindow: RF.formatWindow,
    formatTime: RF.formatTime,

    async init() {
      const user = await RF.session.restore();
      if (user?.role !== "master") return;
      await this.load();
      // Новий наряд приходить без дій майстра — оновлюємо, поки вкладка на екрані.
      setInterval(() => document.visibilityState === "visible" && this.rejecting === null && this.load(), 20000);
    },

    async load() {
      try {
        this.orders = await RF.api("GET", "/api/assignment/my/assignments");
        this.loaded = true;
      } catch (error) {
        RF.toast(RF.errorText(error));
      }
    },

    async accept(order) {
      await this.act(() => RF.api("POST", `/api/assignment/assignments/${order.id}/accept`), "Наряд прийнято");
    },

    startReject(order) {
      this.reason = "";
      this.rejecting = order.id;
    },

    async reject(order) {
      await this.act(
        () => RF.api("POST", `/api/assignment/assignments/${order.id}/reject`, { reason: this.reason }),
        "Ви відмовилися від наряду — його передадуть іншому майстру",
      );
      this.rejecting = null;
    },

    async act(request, done) {
      this.saving = true;
      try {
        await request();
        RF.toast(done, "success");
      } catch (error) {
        RF.toast(RF.errorText(error));
      } finally {
        this.saving = false;
      }
      await this.load();
    },
  }));
});
