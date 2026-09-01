"use client";

import { useEffect, useRef, useState, useCallback } from "react";

export interface Notification {
  id: string;
  channel: string;
  type: string;
  data: any;
  timestamp: string;
}

const WS_URL = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000/ws/notifications";

/**
 * Hook that connects to the Revenue OS WebSocket and returns live notifications.
 * Falls back silently if no token or WS unavailable.
 */
export function useNotifications(channels?: string[]) {
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [connected, setConnected] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectRef = useRef<NodeJS.Timeout | null>(null);

  const addNotification = useCallback((n: Notification) => {
    setNotifications((prev) => [n, ...prev].slice(0, 50)); // keep last 50
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;

    const token = localStorage.getItem("access_token");
    if (!token) return;

    const channelParam = channels?.length ? channels.join(",") : "orders,approvals";
    const url = `${WS_URL}?token=${encodeURIComponent(token)}&channels=${channelParam}`;

    let ws: WebSocket;
    let alive = true;

    function connect() {
      if (!alive) return;
      try {
        ws = new WebSocket(url);
        wsRef.current = ws;

        ws.onopen = () => {
          setConnected(true);
        };

        ws.onmessage = (event) => {
          try {
            const msg = JSON.parse(event.data);
            if (msg.type === "ping") {
              ws.send(JSON.stringify({ type: "pong" }));
              return;
            }
            if (msg.channel && msg.data) {
              addNotification({
                id: `${msg.channel}-${Date.now()}`,
                channel: msg.channel,
                type: msg.data.type || msg.data.event_type || "unknown",
                data: msg.data,
                timestamp: msg.timestamp || new Date().toISOString(),
              });
            }
          } catch {
            // ignore malformed messages
          }
        };

        ws.onclose = () => {
          setConnected(false);
          // Reconnect after 5s, but only if the component is still
          // mounted. Without the alive check the timer could fire
          // after unmount and try to open a new WebSocket that
          // nothing will close. (Phase 5+ Bug #12 fix.)
          if (alive) {
            reconnectRef.current = setTimeout(() => {
              if (alive) connect();
            }, 5000);
          }
        };

        ws.onerror = () => {
          ws.close();
        };
      } catch {
        // WS not available, retry later
        if (alive) {
          reconnectRef.current = setTimeout(() => {
            if (alive) connect();
          }, 5000);
        }
      }
    }

    connect();

    return () => {
      alive = false;
      if (reconnectRef.current) clearTimeout(reconnectRef.current);
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [channels?.join(","), addNotification]);

  return { notifications, connected, clear: () => setNotifications([]) };
}
