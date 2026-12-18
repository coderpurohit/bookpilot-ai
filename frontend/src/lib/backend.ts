/* Is the BookPilot backend reachable? The website can be opened without it (e.g. on Vercel). */
import { useSyncExternalStore } from "react";
import { api, ApiError, API_BASE, getSession, onSignInNeeded, setSession, type Session } from "./api";

export type BackendState = "checking" | "online" | "offline" | "login";

export const REPO_URL = "https://github.com/coderpurohit/bookpilot-ai";
/** Opened on the PC that runs BookPilot (as opposed to the public website). */
export const IS_LOCAL = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);

let state: BackendState = "checking";
let started = false;
const listeners = new Set<() => void>();

function set(next: BackendState) {
  if (next === state) return;
  state = next;
  listeners.forEach((l) => l());
}

async function check() {
  try {
    const s = await api.get<{ required: boolean; signed_in: boolean }>("/api/auth/status").catch(async () => {
      await api.get("/api/health"); // a BookPilot started before the login existed: running, no password
      return { required: false, signed_in: true };
    });
    if (!s.required) setSession(null); // e.g. a session kept from another BookPilot at this address
    set(s.signed_in ? "online" : "login");
  } catch (e) {
    // An error answered by BookPilot itself still means that it is running.
    set(e instanceof ApiError && e.unreachable ? "offline" : "online");
  }
  // A static site without a backend address can't come online later; anything else can.
  if (state === "offline" && (IS_LOCAL || API_BASE)) window.setTimeout(check, 5000);
}

onSignInNeeded.current = () => {
  setSession(null);
  set("login");
};

export async function signIn(password: string) {
  setSession(await api.post<Session>("/api/auth/login", { password }));
  set("online");
}

export async function signOut() {
  await api.post("/api/auth/logout").catch(() => {});
  setSession(null);
  set("login");
}

export const isSignedIn = () => getSession() !== null;

export function useBackend(): BackendState {
  return useSyncExternalStore((l) => {
    listeners.add(l);
    if (!started) {
      started = true;
      void check();
    }
    return () => listeners.delete(l);
  }, () => state);
}
