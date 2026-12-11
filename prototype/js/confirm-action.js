// Shared two-step control for destructive article and timeline actions.
let activeConfirm = null;
function cancelConfirm() {
  if (!activeConfirm) return;
  clearTimeout(activeConfirm.timer);
  const button = activeConfirm.button;
  button.classList.remove("confirm-armed");
  button.setAttribute("aria-label", activeConfirm.label);
  button.setAttribute("aria-expanded", "false");
  button.querySelector(".confirm-word")?.replaceChildren(document.createTextNode(activeConfirm.confirm));
  const status = document.querySelector("#confirm-status");
  if (status) status.textContent = "";
  activeConfirm = null;
}
function confirmAction(event, button, label, execute) {
  if (button.disabled) return;
  if (activeConfirm?.button === button) {
    if (performance.now() - activeConfirm.started < 300) return;
    cancelConfirm();
    button.disabled = true;
    Promise.resolve().then(execute).catch(error => {
      toast(`操作失败：${error.message}，请重试`);
      button.disabled = false;
    });
    return;
  }
  cancelConfirm();
  const confirm = `确认${label}`;
  button.classList.add("confirm-armed");
  button.setAttribute("aria-label", confirm);
  button.setAttribute("aria-expanded", "true");
  const keyboard = event.detail === 0;
  const state = { button, label, confirm, started: performance.now(), timer: null };
  state.timer = setTimeout(cancelConfirm, keyboard ? 6000 : 3000);
  activeConfirm = state;
  const status = document.querySelector("#confirm-status");
  if (status) status.textContent = `再次按下${confirm}`;
}
document.addEventListener("pointerdown", event => {
  if (activeConfirm && !activeConfirm.button.contains(event.target)) cancelConfirm();
}, true);
document.addEventListener("focusin", event => {
  if (activeConfirm && event.target !== activeConfirm.button) cancelConfirm();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && activeConfirm) {
    cancelConfirm();
    event.stopImmediatePropagation();
    event.preventDefault();
  }
}, true);
