// Клієнт · створення, власні заявки й скасування (Requests, A5).
document.addEventListener("alpine:init", () => {
  Alpine.data("clientPage", () => ({
    items: [], loaded: false, saving: false, error: "", timer: null,
    form: { work_type: "electrical", urgency: "normal", district: "kyivskyi", address: "",
      description: "", contact_name: "", contact_phone: "", from: "", to: "" },
    workTypes: ["electrical", "plumbing", "appliance"],
    districts: ["shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi", "industrialnyi",
      "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi"],
    workTypeName: RF.workTypeName, districtName: RF.districtName, formatWindow: RF.formatWindow,
    statusName(status) {
      return { new: "Нова", assigned: "Призначена", in_progress: "У роботі", closed: "Закрита", cancelled: "Скасована" }[status];
    },
    async init() {
      if (!(await RF.requirePage("client"))) return;
      await this.load();
      this.timer = setInterval(() => document.visibilityState === "visible" && this.load(), 5000);
    },
    destroy() { clearInterval(this.timer); },
    async load() {
      try {
        this.items = await RF.api("GET", "/api/requests/requests/my");
        this.loaded = true;
      } catch (error) { RF.toast(RF.errorText(error)); }
    },
    async create() {
      this.error = "";
      if (!this.form.from || !this.form.to || new Date(this.form.to) <= new Date(this.form.from)) {
        this.error = "Вкажіть бажаний інтервал: кінець має бути пізніше за початок.";
        return;
      }
      this.saving = true;
      try {
        const { from, to, ...body } = this.form;
        body.preferred_window = { from: new Date(from).toISOString(), to: new Date(to).toISOString() };
        await RF.api("POST", "/api/requests/requests", body);
        this.form.description = "";
        RF.toast("Заявку створено. Підбираємо майстра.", "success");
        await this.load();
      } catch (error) { this.error = RF.errorText(error); }
      finally { this.saving = false; }
    },
    async cancel(item) {
      if (!confirm("Скасувати цю заявку?")) return;
      this.saving = true;
      try {
        await RF.api("POST", `/api/requests/requests/${item.id}/cancel`);
        RF.toast("Заявку скасовано", "success");
        await this.load();
      } catch (error) { RF.toast(RF.errorText(error)); }
      finally { this.saving = false; }
    },
  }));
});
