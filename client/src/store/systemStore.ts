import { create } from 'zustand';
import { api } from '../api/client';
import type { SystemStatus } from '../api/types';

interface SystemState {
  status: SystemStatus | null;
  reachable: boolean;
  checkedAt: number | null;
  poll(): Promise<void>;
  start(): () => void;
}

export const useSystem = create<SystemState>((set, get) => ({
  status: null,
  reachable: true,
  checkedAt: null,
  async poll() {
    try {
      const status = await api.systemStatus();
      set({ status, reachable: true, checkedAt: Date.now() });
    } catch {
      set({ reachable: false, checkedAt: Date.now() });
    }
  },
  start() {
    void get().poll();
    const id = setInterval(() => void get().poll(), 15_000);
    return () => clearInterval(id);
  },
}));
