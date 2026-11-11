// Сторінка клієнта. Екрани додає сервіс Заявки (задача A5).
document.addEventListener("alpine:init", () => {
  Alpine.data("clientPage", () => ({
    async init() {
      if (!(await RF.requirePage("client"))) return;
    },
  }));
});
