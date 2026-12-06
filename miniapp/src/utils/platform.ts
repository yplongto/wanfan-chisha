/**
 * 双端兼容（iOS & Android）与合规授权接力工具库
 * - iOS 虚拟支付红线守卫
 * - 厨房防息屏常亮锁
 * - 地理位置授权校准 (/api/v1/location/factor)
 * - 采购清单复制与买菜小程序接力
 */

import type { LocationContextResponse, LocationFactorResponse, PlatformRelayConfig } from '@/types/api'
import { apiRequest } from '@/utils/request'

export interface CalibratedLocation {
  lat: number
  lng: number
  city_name: string
  city_tier_factor: number
}

/**
 * 识别当前运行端是否为 iOS（用于严格遵守微信小程序 iOS 虚拟商品规范）
 */
export function isIOSPlatform(): boolean {
  try {
    const sys = uni.getSystemInfoSync()
    return (sys.platform || '').toLowerCase() === 'ios'
  } catch {
    return false
  }
}

/**
 * 厨房跟做模式：开启/关闭屏幕常亮，避免双手沾水沾油触碰屏幕
 */
export function toggleCookingWakeLock(keepOn: boolean): void {
  try {
    uni.setKeepScreenOn({
      keepScreenOn: keepOn,
      fail: () => {
        // H5 桌面浏览器预览环境静默降级
      },
    })
  } catch {
    // 忽略非小程序环境异常
  }
}

export function vibrateLight(): void {
  // #ifndef H5
  try {
    const options = { type: 'light', fail: () => {} }
    uni.vibrateShort?.(options)
  } catch {
    // 不支持短振动的设备静默降级。
  }
  // #endif
}

function confirmLocationSettings(): Promise<boolean> {
  return new Promise((resolve) => {
    uni.showModal({
      title: '开启位置权限',
      content: '开启位置权限后，可以定位商圈并校准附近菜价。也可以手动选择地点。',
      confirmText: '去设置',
      cancelText: '稍后',
      fail: () => resolve(false),
      success: ({ confirm }) => {
        if (!confirm) {
          resolve(false)
          return
        }
        uni.openSetting({
          success: ({ authSetting }) => resolve(authSetting?.['scope.userLocation'] === true),
          fail: () => {
            uni.showToast({ title: '无法打开设置，可以手动选择地点', icon: 'none' })
            resolve(false)
          },
        })
      },
    })
  })
}

async function requestWithLocationPermission<T>(request: () => Promise<T>, failureTitle: string): Promise<T | null> {
  const errorMessage = (error: unknown) => {
    const result = error as { errMsg?: string; message?: string } | null
    return (result?.errMsg ?? result?.message ?? '').toLowerCase()
  }
  try {
    return await request()
  } catch (error) {
    const message = errorMessage(error)
    if (message.includes('cancel')) return null
    if (/deny|denied|authorize/.test(message) && typeof uni.openSetting === 'function') {
      if (!await confirmLocationSettings()) return null
      try {
        return await request()
      } catch (retryError) {
        if (errorMessage(retryError).includes('cancel')) return null
      }
    }
    uni.showToast({ title: failureTitle, icon: 'none' })
    return null
  }
}

export function requestLocationCoordinates(): Promise<UniNamespace.GetLocationSuccess | null> {
  return requestWithLocationPermission(
    () => new Promise((resolve, reject) => uni.getLocation({ type: 'gcj02', success: resolve, fail: reject })),
    '定位不可用，可以手动选择地点',
  )
}

/**
 * 请求地理位置授权并向后端换取城市物价校准系数 (/api/v1/location/factor)
 */
export async function requestAuthorizedLocation(): Promise<CalibratedLocation | null> {
  const loc = await requestLocationCoordinates()
  if (!loc) return null
  const { latitude: lat, longitude: lng } = loc
  try {
    const factor = await apiRequest<LocationFactorResponse>(`/api/v1/location/factor?lat=${lat}&lng=${lng}`)
    return {
      lat,
      lng,
      city_name: factor.city_name || '已校准城市商圈',
      city_tier_factor: factor.city_tier_factor ?? factor.city_factor ?? 1.0,
    }
  } catch {
    uni.showToast({ title: '定位成功，暂用标准城市参考价', icon: 'none' })
    return { lat, lng, city_name: '本地城市商圈', city_tier_factor: 1.0 }
  }
}

export async function chooseMapLocation(): Promise<{ query: string; context: LocationContextResponse } | null> {
  const point = await requestWithLocationPermission<UniNamespace.ChooseLocationSuccess>(
    () => new Promise((resolve, reject) => uni.chooseLocation({ success: resolve, fail: reject })),
    '地图暂不可用，可以手动搜索地点',
  )
  if (!point) return null

  const poiName = point.name.trim() || point.address.trim()
  const query = `lat=${point.latitude}&lng=${point.longitude}&poi_name=${encodeURIComponent(poiName)}`
  try {
    const context = await apiRequest<LocationContextResponse>(`/api/v1/location/factor?${query}&live=true`)
    return { query, context: { ...context, formatted_address: context.formatted_address || point.address } }
  } catch {
    uni.showToast({ title: '暂时无法校准该地点，可以手动选择城市', icon: 'none' })
    return null
  }
}

export function openMapNavigation(target: { lat: number; lng: number; name: string; address?: string }): void {
  const address = target.address || target.name
  const copyAddress = () => uni.setClipboardData({
    data: address,
    showToast: false,
    success: () => uni.showToast({ title: '地址已复制，可粘贴到地图搜索', icon: 'none' }),
    fail: () => uni.showToast({ title: '无法复制地址，请在地图中搜索市场名称', icon: 'none' }),
  })
  // #ifdef MP-WEIXIN
  try {
    uni.openLocation({ latitude: target.lat, longitude: target.lng, name: target.name, address, scale: 18, fail: copyAddress })
    return
  } catch {
    // 地图调用异常时仍可复制地址。
  }
  // #endif
  copyAddress()
}

export function relayToGroceryPlatform(
  target: Pick<PlatformRelayConfig, 'platform_name' | 'jump_mode' | 'wx_app_id' | 'wx_path' | 'relay_instruction'>,
  clipboardText: string,
  clipboardKind: 'list' | 'keyword' = 'list',
): void {
  if (!clipboardText.trim()) {
    uni.showToast({ title: '当前没有需要购买的食材', icon: 'none' })
    return
  }
  const clipboardLabel = clipboardKind === 'keyword' ? '搜购词' : '清单'
  const searchHint = clipboardKind === 'keyword' ? '可直接粘贴搜购词搜索。' : '可粘贴采购词搜索。'
  const showCopied = () => uni.showModal({
    title: `「${target.platform_name}」${clipboardLabel}已复制`,
    content: [`打开${target.platform_name}后，${searchHint}`, target.relay_instruction].filter(Boolean).join('\n'),
    confirmText: '我知道了',
    showCancel: false,
  })
  uni.setClipboardData({
    data: clipboardText,
    showToast: false,
    fail: () => uni.showToast({ title: `复制${clipboardLabel}失败，请重试`, icon: 'none' }),
    success: () => {
      // #ifdef MP-WEIXIN
      if (target.jump_mode === 'wx_miniprogram' && target.wx_app_id) {
        const appId = target.wx_app_id
        const notifyCopied = () => uni.showToast({
          title: `${clipboardLabel}已复制，可在微信搜索${target.platform_name}`,
          icon: 'none',
        })
        uni.showModal({
          title: `前往「${target.platform_name}」采购`,
          content: [`${clipboardLabel}已复制，打开后${searchHint}`, target.relay_instruction].filter(Boolean).join('\n'),
          confirmText: '立即前往',
          cancelText: '稍后',
          fail: notifyCopied,
          success: ({ confirm }) => {
            if (!confirm) return
            uni.navigateToMiniProgram({ appId, path: target.wx_path || undefined, fail: notifyCopied })
          },
        })
        return
      }
      // #endif
      showCopied()
    },
  })
}
