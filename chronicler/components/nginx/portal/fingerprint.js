const fingerprint = document.getElementById("fingerprint");

fetch("/start/fingerprint.txt", { cache: "no-store" })
  .then((response) => {
    if (!response.ok) throw new Error("Fingerprint unavailable");
    return response.text();
  })
  .then((text) => {
    const value = text.trim();
    if (!/^(?:[0-9A-F]{2}:){31}[0-9A-F]{2}$/.test(value)) {
      throw new Error("Invalid fingerprint");
    }
    fingerprint.textContent = value;
  })
  .catch(() => {
    fingerprint.textContent = "当前无法显示，请向管理员核对。";
  });
