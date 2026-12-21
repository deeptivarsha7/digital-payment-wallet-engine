import { newIdempotencyKey } from "../services/api";

const KEY_PREFIX = "nexora_idem:";

/**
 * Load a session-persisted idempotency key so browser reloads during an ambiguous
 * network outcome reuse the exact same duplicate-protection key until rotated cleanly.
 */
export function loadOrCreateIdempotencyKey(scope: string): string {
  if (typeof window === "undefined" || !window.sessionStorage) {
    return newIdempotencyKey();
  }
  const storageKey = `${KEY_PREFIX}${scope}`;
  const existing = window.sessionStorage.getItem(storageKey);
  if (existing && existing.trim().length >= 8) {
    return existing;
  }
  const fresh = newIdempotencyKey();
  window.sessionStorage.setItem(storageKey, fresh);
  return fresh;
}

export function rotateIdempotencyKey(scope: string): string {
  const fresh = newIdempotencyKey();
  if (typeof window !== "undefined" && window.sessionStorage) {
    window.sessionStorage.setItem(`${KEY_PREFIX}${scope}`, fresh);
  }
  return fresh;
}
