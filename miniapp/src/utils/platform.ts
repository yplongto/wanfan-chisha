/**
 * 双端兼容（iOS & Android）与合规授权接力工具库
 * - iOS 虚拟支付红线守卫
 * - 厨房防息屏常亮锁
 * - 地理位置授权校准 (/api/v1/location/factor)
 * - 剪贴板关键词写入 + 小象超市/叮咚买菜小程序唤起接力
 */

import type { LocationFactorResponse, PlatformRelayConfig } from '@/types/api'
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

/**
 * 请求地理位置授权并向后端换取城市物价校准系数 (/api/v1/location/factor)
 */
export function requestAuthorizedLocation(): Promise<CalibratedLocation | null> {
  return new Promise((resolve) => {
    uni.getLocation({
      type: 'gcj02',
      success: async (loc) => {
        try {
          const factorRes = await apiRequest<LocationFactorResponse>(
            `/api/v1/location/factor?lat=${loc.latitude}&lng=${loc.longitude}`,
            'GET',
          )
          const factor = factorRes.city_tier_factor ?? factorRes.city_factor ?? 1.0
          resolve({
            lat: loc.latitude,
            lng: loc.longitude,
            city_name: factorRes.city_name || '已校准城市商圈',
            city_tier_factor: factor,
          })
        } catch {
          uni.showToast({
            title: '定位成功，暂用标准城市参考价',
            icon: 'none',
          })
          resolve({
            lat: loc.latitude,
            lng: loc.longitude,
            city_name: '本地城市商圈',
            city_tier_factor: 1.0,
          })
        }
      },
      fail: () => {
        uni.showToast({
          title: '未开启定位，已使用标准城市参考菜价',
          icon: 'none',
        })
        resolve(null)
      },
    })
  })
}

/**
 * 合规剪贴板精准清单写入 + 一键唤起小象超市/叮咚买菜小程序（盒马引导复制清单去 App）
 */
export function relayToGroceryPlatform(
  target: PlatformRelayConfig,
  clipboardText: string,
): void {
  uni.setClipboardData({
    data: clipboardText,
    showToast: false,
    success: () => {
      if (target.jump_mode === 'wx_miniprogram' && target.wx_app_id) {
        uni.showModal({
          title: `前往「${target.platform_name}」采购`,
          content: target.relay_instruction,
          confirmText: '立即前往',
          cancelText: '稍后',
          success: (modalRes) => {
            if (modalRes.confirm && target.wx_app_id) {
              uni.navigateToMiniProgram({
                appId: target.wx_app_id,
                path: target.wx_path || undefined,
                fail: () => {
                  uni.showToast({
                    title: '采购词已复制，请在微信搜索对应小程序粘贴加购',
                    icon: 'none',
                  })
                },
              })
            }
          },
        })
      } else {
        uni.showModal({
          title: `「${target.platform_name}」清单已复制`,
          content: target.relay_instruction,
          confirmText: '我知道了',
          showCancel: false,
        })
      }
    },
  })
}
