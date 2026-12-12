const $ = (id) => document.getElementById(id);
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

//----- a 401 anywhere reloads the page, which then serves the login form.
async function api(path, options) {
  const res = await fetch(path, options);
  if (res.status === 401) { location.reload(); throw new Error("login required"); }
  return res;
}
async function post(path, body) {
  const res = await api(path, { method: "POST", headers: { "Content-Type": "application/json" },
                                body: JSON.stringify(body || {}) });
  let data = {};
  try { data = await res.json(); } catch (e) {}
  return { res, data };
}
async function signOut(ev) {
  ev.preventDefault();
  try { await fetch("/api/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); }
  catch (e) {}
  location.href = "/admin";
}
function authPill(s) {
  const off = s.auth && s.auth.enabled === false;
  $("authoff").style.display = off ? "" : "none";
  $("signout").style.display = off ? "none" : "";
}
async function status() {
  let s;
  try { s = await (await api("/api/status")).json(); } catch (e) { return null; }
  authPill(s);
  const open = $("opencount");
  if (open) open.textContent = (s.counts.open || 0) + " open";
  const key = $("nokey");
  if (key) key.style.display = s.tmdb_key_set ? "none" : "";
  return s;
}
function stamp(seconds) {
  if (!seconds) return "-";
  const d = new Date(seconds * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

//----- The header menu
$("menu-btn").addEventListener("click", (ev) => {
  ev.stopPropagation();
  const open = !$("menu-list").classList.contains("open");
  $("menu-list").classList.toggle("open", open);
  $("menu-btn").setAttribute("aria-expanded", open ? "true" : "false");
});
function closeMenu() {
  $("menu-list").classList.remove("open");
  $("menu-btn").setAttribute("aria-expanded", "false");
}
document.addEventListener("click", (ev) => { if (!ev.target.closest("#menu")) closeMenu(); });
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeMenu(); });
