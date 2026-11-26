// Заявки · пошук диспетчера й знеособлена історія адреси (ПЗ4).
document.addEventListener("alpine:init", () => {
  Alpine.data("requestSearch", () => ({
    form: { q: "", status: "", work_type: "", district: "", master_id: "", sort: "created_at", order: "desc" },
    items: [], total: 0, offset: 0, limit: 10, loading: false, error: "", selected: null,
    historyItems: [], historyTotal: 0, historyOffset: 0, historyAddress: "", historyLoaded: false,
    workTypes: ["electrical", "plumbing", "appliance"],
    districts: ["shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi", "industrialnyi",
      "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi"],
    statuses: { new: "Нова", assigned: "Призначена", in_progress: "У роботі", closed: "Закрита", cancelled: "Скасована" },
    workTypeName: RF.workTypeName, districtName: RF.districtName, formatTime: RF.formatTime,
    async init() {
      if ((await RF.session.restore())?.role === "dispatcher") await this.load(0);
    },
    async load(offset = 0) {
      if (this.loading) return;
      this.loading = true; this.error = "";
      try {
        const query = new URLSearchParams({ limit: this.limit, offset });
        for (const [key, value] of Object.entries(this.form)) if (value.trim()) query.set(key, value.trim());
        const data = await RF.api("GET", "/api/requests/requests?" + query);
        this.items = data.items; this.total = data.total; this.offset = data.offset;
      } catch (error) { this.error = RF.errorText(error); }
      finally { this.loading = false; }
    },
    async addressHistory(offset = 0) {
      if (this.loading) return;
      this.loading = true; this.error = "";
      try {
        const query = new URLSearchParams({ address: this.historyAddress, limit: this.limit, offset });
        const data = await RF.api("GET", "/api/requests/requests/by-address?" + query);
        this.historyItems = data.items; this.historyTotal = data.total;
        this.historyOffset = data.offset; this.historyLoaded = true;
      } catch (error) { this.error = RF.errorText(error); }
      finally { this.loading = false; }
    },
    async showHistory(item) {
      this.historyAddress = item.address;
      await this.addressHistory(0);
    },
  }));
});
