let noticeTimer = null;

export function notify(message, kind = "error") {
  const notice = document.querySelector("#app-notice");
  if (!notice) return;
  clearTimeout(noticeTimer);
  notice.textContent = message;
  notice.className = `app-notice ${kind}`;
  notice.hidden = false;
  noticeTimer = setTimeout(() => { notice.hidden = true; }, 6000);
}
