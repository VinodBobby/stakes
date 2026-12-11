export type ScopedRequestCache<T> = {
  get(
    scope: string,
    load: () => Promise<T>,
    options?: { refresh?: boolean },
  ): Promise<T>;
  invalidate(scope: string): void;
  clear(): void;
};

type CacheEntry<T> = {
  requestId: number;
  value?: T;
  expiresAt: number;
  promise?: Promise<T>;
};

export function createScopedRequestCache<T>(
  maxAgeMs: number,
  now: () => number = Date.now,
): ScopedRequestCache<T> {
  const entries = new Map<string, CacheEntry<T>>();

  return {
    get(scope, load, { refresh = false } = {}) {
      let entry = entries.get(scope);
      if (!entry) {
        entry = { requestId: 0, expiresAt: 0 };
        entries.set(scope, entry);
      }

      if (entry.promise) {
        return entry.promise;
      }
      if (!refresh && entry.expiresAt > now()) {
        return Promise.resolve(entry.value as T);
      }

      const requestId = ++entry.requestId;
      const request = Promise.resolve().then(load);
      entry.promise = request;
      request.then(
        (value) => {
          if (entries.get(scope) !== entry || entry.requestId !== requestId) {
            return;
          }
          entry.value = value;
          entry.expiresAt = now() + maxAgeMs;
          entry.promise = undefined;
        },
        () => {
          if (entries.get(scope) !== entry || entry.requestId !== requestId) {
            return;
          }
          entry.expiresAt = 0;
          entry.promise = undefined;
        },
      );
      return request;
    },

    invalidate(scope) {
      const entry = entries.get(scope);
      if (entry) {
        entry.requestId += 1;
        entry.expiresAt = 0;
        entry.promise = undefined;
      }
    },

    clear() {
      entries.clear();
    },
  };
}
