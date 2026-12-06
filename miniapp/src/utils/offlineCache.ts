const PREFIX = 'wf_cache_v1_'

export const offlineCacheKeys = {
  menu: 'menu_snapshot',
  grocery: 'grocery_snapshot',
  fridge: 'fridge_snapshot',
  bestValue: 'best_value_snapshot',
  bestValueSWR: 'best_value_swr:',
  seasonalHighlights: 'seasonal_highlights:',
  cities: 'cities',
} as const

function formatTime(timestamp: number): string {
  const date = new Date(timestamp)
  return [date.getHours(), date.getMinutes()].map((part) => String(part).padStart(2, '0')).join(':')
}

export function writeOfflineCache<T>(key: string, data: T): string {
  const savedAt = Date.now()
  try {
    uni.setStorageSync(PREFIX + key, JSON.stringify({ data, savedAt }))
  } catch {
    // 存储受限时继续使用内存里的数据。
  }
  return formatTime(savedAt)
}

export function readCacheEntry<T>(
  key: string,
  ttlMs = Infinity,
): { data: T; updatedAt: number; savedAt: string; isExpired: boolean } | null {
  try {
    const raw: unknown = uni.getStorageSync(PREFIX + key)
    if (typeof raw !== 'string' || !raw) return null
    const entry = JSON.parse(raw) as { data?: T; savedAt?: number } | null
    if (entry?.data === undefined || typeof entry.savedAt !== 'number'
      || Number.isNaN(new Date(entry.savedAt).getTime())) return null
    return {
      data: entry.data,
      updatedAt: entry.savedAt,
      savedAt: formatTime(entry.savedAt),
      isExpired: Date.now() - entry.savedAt >= ttlMs,
    }
  } catch {
    return null
  }
}

export function readOfflineCache<T>(key: string): { data: T; savedAt: string } | null {
  const entry = readCacheEntry<T>(key)
  return entry && { data: entry.data, savedAt: entry.savedAt }
}

export function removeCacheByPrefix(prefix: string): void {
  try {
    const { keys } = uni.getStorageInfoSync()
    for (const key of keys) {
      if (!key.startsWith(PREFIX + prefix)) continue
      try {
        uni.removeStorageSync(key)
      } catch {
        // 单个键删除失败时继续清理其余匹配项。
      }
    }
  } catch {
    // 本地存储不可用时由调用方清理本次会话中的状态。
  }
}
