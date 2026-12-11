"use client";

import { useEffect } from "react";

export function usePoll(task: (signal: AbortSignal) => Promise<void>, enabled: boolean, interval = 4000, revision = 0) {
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function tick() {
      try {
        await task(controller.signal);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(tick, interval);
      }
    }
    void tick();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [task, enabled, interval, revision]);
}
