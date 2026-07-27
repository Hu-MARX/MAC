export function connectRealtime(onEvent) {
  let reconnectAttempt = 0;
  let reconnectTimer = null;
  let socket = null;

  const updateStatus = (connected) => {
    const status = document.querySelector("#ws-status");
    status.textContent = connected ? "● 已连接" : "● 未连接";
    status.className = connected ? "ws-on" : "ws-off";
  };

  const connect = () => {
    clearTimeout(reconnectTimer);
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${location.host}/ws`);
    socket.onopen = () => {
      reconnectAttempt = 0;
      updateStatus(true);
    };
    socket.onclose = () => {
      updateStatus(false);
      const delay = Math.min(30000, 1000 * (2 ** reconnectAttempt));
      reconnectAttempt += 1;
      reconnectTimer = setTimeout(connect, delay);
    };
    socket.onmessage = (event) => {
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      onEvent(message);
    };
  };

  connect();
  return () => {
    clearTimeout(reconnectTimer);
    if (socket) socket.close();
  };
}
