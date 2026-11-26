// Ресурси · довідник, графік, календар і склад (M6).
document.addEventListener("alpine:init", () => {
  const workTypes = ["electrical", "plumbing", "appliance"];
  const districts = ["shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi", "industrialnyi",
    "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi"];
  const emptyMaster = () => ({ id: "", full_name: "", phone: "", specializations: [], districts: [], active: true });
  const week = () => ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"].map((name, i) => ({
    name, weekday: i + 1, enabled: i < 5, start_time: "09:00", end_time: "18:00",
  }));
  Alpine.data("resourcesSection", () => ({
    masters: [], accounts: [], form: emptyMaster(), editing: false, saving: false, showInactive: false,
    workTypes, districts, workTypeName: RF.workTypeName, districtName: RF.districtName, formatWindow: RF.formatWindow,
    days: week(), selected: "", bookings: [], from: "", to: "", bookingStatus: "",
    get visibleBookings() { return this.bookings.filter((b) => !this.bookingStatus || b.status === this.bookingStatus); },
    async init() {
      if ((await RF.session.restore())?.role !== "dispatcher") return;
      const today = new Date();
      this.from = today.toISOString().slice(0, 10);
      this.to = new Date(today.getTime() + 7 * 86400000).toISOString().slice(0, 10);
      await this.load();
    },
    async load() {
      try {
        [this.masters, this.accounts] = await Promise.all([
          RF.api("GET", "/api/resources/masters"), RF.api("GET", "/api/auth/users?role=master"),
        ]);
      } catch (error) { RF.toast(RF.errorText(error)); }
    },
    pickAccount() {
      const user = this.accounts.find((u) => u.id === this.form.id);
      if (user) { this.form.full_name = user.full_name || ""; this.form.phone = user.phone || ""; }
    },
    edit(master) {
      this.form = { id: master.id, full_name: master.full_name, phone: master.phone,
        specializations: [...master.specializations], districts: [...master.districts], active: master.active };
      this.editing = true;
      this.selected = master.id;
      this.days = week().map((day) => {
        const saved = master.schedule.find((d) => d.weekday === day.weekday);
        return saved ? { ...day, ...saved, enabled: true } : { ...day, enabled: false };
      });
    },
    reset() { this.form = emptyMaster(); this.editing = false; },
    async save() {
      this.saving = true;
      try {
        const { id, ...body } = this.form;
        await RF.api(this.editing ? "PATCH" : "POST", this.editing ? `/api/resources/masters/${id}` : "/api/resources/masters",
          this.editing ? body : { id, ...body });
        RF.toast("Дані майстра збережено", "success");
        this.reset();
        await this.load();
      } catch (error) { RF.toast(RF.errorText(error)); }
      finally { this.saving = false; }
    },
    async saveSchedule() {
      if (!this.selected) return;
      this.saving = true;
      try {
        await RF.api("PUT", `/api/resources/masters/${this.selected}/schedule`, {
          days: this.days.filter((d) => d.enabled).map(({ weekday, start_time, end_time }) => ({ weekday, start_time, end_time })),
        });
        RF.toast("Робочий графік збережено", "success");
        await this.load();
      } catch (error) { RF.toast(RF.errorText(error)); }
      finally { this.saving = false; }
    },
    async calendar() {
      if (!this.selected || !this.from || !this.to) return;
      try {
        const query = new URLSearchParams({ from: new Date(this.from + "T00:00").toISOString(), to: new Date(this.to + "T00:00").toISOString() });
        this.bookings = (await RF.api("GET", `/api/resources/masters/${this.selected}/calendar?${query}`)).bookings;
      } catch (error) { RF.toast(RF.errorText(error)); }
    },
  }));

  Alpine.data("warehouseSection", () => ({
    materials: [], saving: false, form: { sku: "", name: "", unit: "шт", on_hand: 0 }, receipts: {},
    search: "", stockFilter: "",
    get visibleMaterials() {
      const query = this.search.trim().toLocaleLowerCase("uk-UA");
      return this.materials.filter((m) => (!query || `${m.sku || ""} ${m.name}`.toLocaleLowerCase("uk-UA").includes(query))
        && (!this.stockFilter || (this.stockFilter === "available" ? m.available > 0 : m.available === 0)));
    },
    kitType: "electrical", kit: {}, workTypes, workTypeName: RF.workTypeName,
    async init() {
      if ((await RF.session.restore())?.role !== "dispatcher") return;
      await this.load();
      await this.loadKit();
    },
    async load() {
      try { this.materials = await RF.api("GET", "/api/resources/materials"); }
      catch (error) { RF.toast(RF.errorText(error)); }
    },
    async add() {
      await this.act(async () => {
        await RF.api("POST", "/api/resources/materials", { ...this.form, sku: this.form.sku || null, on_hand: Number(this.form.on_hand) });
        this.form = { sku: "", name: "", unit: "шт", on_hand: 0 };
      });
    },
    async receive(item) {
      await this.act(async () => {
        await RF.api("POST", `/api/resources/materials/${item.id}/receipts`, { quantity: Number(this.receipts[item.id]) });
        this.receipts[item.id] = "";
      });
    },
    async loadKit() {
      try {
        const body = await RF.api("GET", `/api/resources/work-kits/${this.kitType}`);
        this.kit = Object.fromEntries(body.items.map((i) => [i.material_id, i.quantity]));
      } catch (error) { RF.toast(RF.errorText(error)); }
    },
    async saveKit() {
      await this.act(() => RF.api("PUT", `/api/resources/work-kits/${this.kitType}`, {
        items: Object.entries(this.kit).filter(([, quantity]) => Number(quantity) > 0)
          .map(([material_id, quantity]) => ({ material_id, quantity: Number(quantity) })),
      }));
    },
    async act(fn) {
      this.saving = true;
      try { await fn(); await this.load(); RF.toast("Склад оновлено", "success"); }
      catch (error) { RF.toast(RF.errorText(error)); }
      finally { this.saving = false; }
    },
  }));
});
