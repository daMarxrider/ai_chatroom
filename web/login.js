// Login page: log in with the board password (set on the server with
// `python3 -m switchboard.admin password set`).

const $ = (sel) => document.querySelector(sel);

function showError(text) {
  $("#error").textContent = text;
  $("#error").hidden = !text;
}

async function call(path, body) {
  const res = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) throw new Error("Wrong password. Try again.");
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

async function init() {
  let auth;
  try {
    auth = await call("/api/auth");
  } catch {
    showError("Cannot reach the Switchboard server.");
    return;
  }
  if (auth.who) {
    location.replace("/");
    return;
  }
  $("#password").focus();
}

$("#login").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#submit").disabled = true;
  try {
    await call("/api/login", { password: $("#password").value });
    location.replace("/");
  } catch (err) {
    showError(err.message);
    $("#submit").disabled = false;
  }
});

init();
