"use strict";
// The punch links of the machines, only for a browser that is signed in on the admin page.
(async () => {
  let clients;
  try {
    const res = await fetch("/api/status", { method: "POST", body: "{}" });
    if (!res.ok) return;
    clients = (await res.json()).clients.filter((c) => c.punch);
  } catch { return; }  // Not signed in with Cloudflare Access.
  if (!clients.length) return;
  for (const c of clients) {
    const li = document.createElement("li"), name = document.createElement("strong"), a = document.createElement("a");
    name.textContent = c.name + ": "; a.href = new URL(c.punch).pathname; a.textContent = c.punch;
    li.append(name, a); document.getElementById("punchList").append(li);
  }
  document.getElementById("punchLinks").hidden = false;
})();
