// Сторінка диспетчера. Розділ «Користувачі» — Auth (K3); решту додають
// власники сервісів (K8, M6).
document.addEventListener("alpine:init", () => {
  const emptyForm = () => ({ email: "", role: "master", full_name: "", phone: "" });

  Alpine.data("dispatcherPage", () => ({
    users: [],
    form: emptyForm(),
    saving: false,
    roleName: RF.roleName,

    async init() {
      if (!(await RF.requirePage("dispatcher"))) return;
      await this.load();
    },

    async load() {
      try {
        this.users = await RF.api("GET", "/api/auth/users");
      } catch (error) {
        RF.toast(RF.errorText(error));
      }
    },

    async invite() {
      this.saving = true;
      const body = { email: this.form.email, role: this.form.role };
      if (this.form.full_name) body.full_name = this.form.full_name;
      if (this.form.phone) body.phone = this.form.phone;
      try {
        const user = await RF.api("POST", "/api/auth/users", body);
        RF.toast(`Запрошено ${user.email} як «${RF.roleName(user.role)}»`, "success");
        this.form = emptyForm();
        await this.load();
      } catch (error) {
        RF.toast(RF.errorText(error));
      } finally {
        this.saving = false;
      }
    },

    // Власну роль у таблиці не змінити: випадковий вибір у списку позбавив
    // би диспетчера доступу до цієї сторінки.
    isSelf(user) {
      return user.id === this.$store.auth.user?.id;
    },

    // Зміна ролі відкликає сесії користувача — новий вхід уже з новою роллю.
    async changeRole(user, select) {
      const role = select.value;
      if (role === user.role) return;
      if (!confirm(`Змінити роль ${user.email} на «${RF.roleName(role)}»? Користувач увійде знову вже з новою роллю.`)) {
        select.value = user.role;
        return;
      }
      try {
        await RF.api("PATCH", `/api/auth/users/${user.id}`, { role });
        RF.toast(`${user.email}: тепер «${RF.roleName(role)}»`, "success");
      } catch (error) {
        RF.toast(RF.errorText(error));
      }
      await this.load();
    },

    async toggle(user) {
      if (user.active && !confirm(`Вимкнути ${user.email}? Сесії користувача буде завершено, увійти знову не вийде.`)) return;
      try {
        await RF.api("PATCH", `/api/auth/users/${user.id}`, { active: !user.active });
        await this.load();
      } catch (error) {
        RF.toast(RF.errorText(error));
      }
    },
  }));
});
