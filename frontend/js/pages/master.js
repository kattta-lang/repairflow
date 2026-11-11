// Сторінка майстра. Екрани додають Призначення (K8) і Заявки (A5).
document.addEventListener("alpine:init", () => {
  Alpine.data("masterPage", () => ({
    async init() {
      if (!(await RF.requirePage("master"))) return;
    },
  }));
});
