// Диспетчер · черга нерозібраних заявок і ручне призначення (сервіс Призначення, K7–K8).
document.addEventListener("alpine:init", () => {
  const REASONS = {
    no_candidates: "немає майстрів за профілем",
    no_free_slot: "немає вільного часу",
    attempts_exhausted: "майстри відмовилися",
    insufficient_stock: "бракує матеріалів",
    unknown_material: "немає комплекту матеріалів",
  };

  Alpine.data("queueSection", () => ({
    items: [],
    loaded: false,
    open: null,
    masters: [],
    saving: false,
    workTypeName: RF.workTypeName,
    districtName: RF.districtName,
    formatWindow: RF.formatWindow,
    reasonText: (reason) => REASONS[reason] || reason,

    async init() {
      const user = await RF.session.restore();
      if (user?.role !== "dispatcher") return;
      await this.load();
      // Черга поповнюється без участі диспетчера — оновлюємо, поки вкладка на екрані.
      setInterval(() => document.visibilityState === "visible" && this.open === null && this.load(), 20000);
    },

    async load() {
      try {
        this.items = await RF.api("GET", "/api/assignment/queue");
        this.loaded = true;
      } catch (error) {
        RF.toast(RF.errorText(error));
      }
    },

    async choose(item) {
      if (this.open === item.assignment_id) {
        this.open = null;
        return;
      }
      try {
        this.masters = await RF.api("GET", `/api/assignment/assignments/${item.assignment_id}/candidates`);
        this.open = item.assignment_id;
      } catch (error) {
        RF.toast(RF.errorText(error));
      }
    },

    async assign(item, master) {
      this.saving = true;
      try {
        await RF.api("POST", `/api/assignment/assignments/${item.assignment_id}/manual`, { master_id: master.master_id });
        RF.toast(`Заявку передано: ${master.full_name}. Далі — бронювання часу й матеріалів.`, "success");
        this.open = null;
        await this.load();
      } catch (error) {
        RF.toast(RF.errorText(error));
      } finally {
        this.saving = false;
      }
    },
  }));
});
