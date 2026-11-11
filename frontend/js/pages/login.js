// Сторінка входу: кнопка Google; уже увійшли — одразу на свою сторінку.
function loadGoogleIdentity() {
  return new Promise((resolve, reject) => {
    if (window.google?.accounts?.id) return resolve();
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.onload = resolve;
    script.onerror = () => reject(new Error("Google Identity Services недоступні"));
    document.head.appendChild(script);
  });
}

document.addEventListener("alpine:init", () => {
  Alpine.data("loginPage", () => ({
    busy: true,
    notice: "",

    async init() {
      const user = await RF.session.restore();
      if (user) {
        location.replace(RF.homeFor(user.role));
        return;
      }
      this.busy = false;

      let config;
      try {
        config = await RF.api("GET", "/api/auth/config");
      } catch (error) {
        this.notice = "Сервіс входу недоступний: " + RF.errorText(error);
        return;
      }
      if (!config.google_client_id) {
        this.notice = "Вхід через Google не налаштовано: додайте GOOGLE_CLIENT_ID у .env і перезапустіть Auth.";
        return;
      }
      try {
        await loadGoogleIdentity();
      } catch {
        this.notice = "Не вдалося завантажити вхід Google — перевірте підключення до інтернету.";
        return;
      }
      google.accounts.id.initialize({
        client_id: config.google_client_id,
        callback: (response) => this.signIn(response.credential),
        ux_mode: "popup",
      });
      google.accounts.id.renderButton(document.getElementById("google-button"), {
        theme: "outline",
        size: "large",
        shape: "pill",
        text: "signin_with",
        locale: "uk",
      });
    },

    async signIn(credential) {
      try {
        const user = await RF.session.loginWithGoogle(credential);
        location.replace(RF.homeFor(user.role));
      } catch (error) {
        this.notice = RF.errorText(error);
      }
    },
  }));
});
